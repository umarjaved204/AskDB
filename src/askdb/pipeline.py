"""Question to SQL to guardrails to run to result."""
import logging
from typing import NamedTuple

from psycopg.errors import QueryCanceled
from sqlalchemy.exc import SQLAlchemyError

from askdb.config import GUARDRAILS, MAX_ROWS, QUERY_TIMEOUT_SECONDS
from askdb.db import connect, run_sql
from askdb.generate import SQLReply, generate_sql
from askdb.guardrails.explain_cost import check_scan
from askdb.guardrails.limits import limit_rows
from askdb.guardrails.report import check_sql
from askdb.llm import LLMError
from askdb.prompts import build_system_prompt
from askdb.schema import get_foreign_keys, get_sample_values, get_schema
from askdb.schema_filter import filter_schema

log = logging.getLogger(__name__)


class QueryError(Exception):
    """The question has no result. The message is safe to show in the UI."""


class Answer(NamedTuple):
    reply: SQLReply  # its SQL is what ran, with the row limit
    columns: list[str]
    rows: list[tuple]


class Clarification(NamedTuple):
    """The question is ambiguous. Each interpretation is a full question that can be asked instead."""

    interpretations: list[str]


def _block_if(reason: str | None, sql: str) -> None:
    if reason:
        log.warning("Blocked: %s SQL: %s", reason, sql)
        raise QueryError(f"This query was blocked. {reason}")


def answer(question: str) -> Answer | Clarification:
    """Turn the question into SQL, run it read-only and return the result. Ambiguous questions are not run."""
    try:
        conn = connect()
    except SQLAlchemyError as error:
        log.exception("Database connection failed")
        raise QueryError("The database is unavailable right now. Please try again in a minute.") from error
    with conn:
        context = get_schema(conn), get_foreign_keys(conn), get_sample_values(conn)
        try:
            context = filter_schema(question, *context)
        except Exception:  # for example, the model could not be downloaded: the whole schema works too
            log.exception("Schema filter failed, using the whole schema")
        reply = generate_sql(build_system_prompt(*context), question)
        if not reply.answerable:
            raise QueryError("This database cannot answer that. Try a question about its music, customers or sales.")
        if len(reply.interpretations) > 1:  # a single one leaves nothing to choose
            return Clarification(reply.interpretations)
        _block_if(check_sql(reply.sql, get_schema(conn, include_hidden=True)).message, reply.sql)
        reply.sql = limit_rows(reply.sql)
        try:
            if GUARDRAILS["timeout"]:
                run_sql(conn, f"SET LOCAL statement_timeout = {int(QUERY_TIMEOUT_SECONDS * 1000)}")  # milliseconds
            if GUARDRAILS["scan"]:
                _block_if(check_scan(run_sql(conn, f"EXPLAIN (FORMAT JSON) {reply.sql}").scalar_one()), reply.sql)
            result = run_sql(conn, reply.sql)
            rows = [tuple(row) for row in result]
        except SQLAlchemyError as error:
            log.exception("Query failed: %s", reply.sql)
            if isinstance(getattr(error, "orig", None), QueryCanceled):
                raise QueryError("That query took too long and was stopped. Try a narrower question.") from error
            raise QueryError("That question produced a query that did not run. Try rewording it.") from error
        return Answer(reply, list(result.keys()), rows)


if __name__ == "__main__":  # ask in the terminal: python -m askdb.pipeline
    choices: dict[str, str] = {}
    while question := input("\nQuestion (Enter to quit): ").strip():
        question = choices.get(question, question)
        choices = {}
        try:
            result = answer(question)
        except (LLMError, QueryError) as error:
            print(error)
            continue
        if isinstance(result, Clarification):
            choices = {str(number): text for number, text in enumerate(result.interpretations, 1)}
            print("\nThat question can mean different things. Type a number, or reword the question:")
            for number, text in choices.items():
                print(f"{number}. {text}")
            continue
        reply = result.reply
        print(f"\n{reply.sql}\n\n{reply.explanation}")
        print(f"Confidence: {reply.confidence:.0%} (the model's own estimate)")
        print(f"Tables: {', '.join(reply.tables)}\nColumns: {', '.join(reply.columns)}")
        print(f"\n{' | '.join(result.columns)}")
        for row in result.rows[:20]:
            print(" | ".join(map(str, row)))
        print(f"({len(result.rows)} rows, first 20 shown)" if len(result.rows) > 20 else f"({len(result.rows)} rows)")
        if len(result.rows) == MAX_ROWS:
            print(f"Results stop at {MAX_ROWS} rows, so there may be more.")
