"""Question to SQL to guardrails to run to sanity checks and back-translation and
a second SQL version to result with a confidence score."""
import logging
from time import perf_counter
from typing import NamedTuple

import pandas as pd
from psycopg.errors import QueryCanceled
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from askdb.config import GUARDRAILS, MAX_ROWS, MULTI_QUERY, QUERY_TIMEOUT_SECONDS
from askdb.db import connect, run_sql
from askdb.generate import SQLReply, generate_sql
from askdb.guardrails.audit import record
from askdb.guardrails.explain_cost import check_scan
from askdb.guardrails.limits import limit_rows
from askdb.guardrails.report import check_sql
from askdb.llm import LLMError
from askdb.prompts import build_system_prompt, describe_schema
from askdb.schema import get_foreign_keys, get_sample_values, get_schema
from askdb.schema_filter import filter_schema
from askdb.validation.backtranslate import BackTranslation, back_translate
from askdb.validation.confidence import Confidence, score_confidence
from askdb.validation.multi_query import SecondVersion, find_difference
from askdb.validation.sanity import check_result

log = logging.getLogger(__name__)


class QueryError(Exception):
    """The question has no result. The message is safe to show in the UI."""


class Answer(NamedTuple):
    reply: SQLReply  # its SQL is what ran, with the row limit
    data: pd.DataFrame  # its length is the row count
    seconds: float
    plan: list[dict] | None  # EXPLAIN (FORMAT JSON) output; None when the scan rule is off
    back_translation: BackTranslation | None  # None: not checked, because the LLM failed
    warnings: list[str] | None  # from the sanity checks; None: not checked
    second: SecondVersion | None  # None: not compared, because it is off, failed or was blocked
    confidence: Confidence


class Clarification(NamedTuple):
    """The question is ambiguous. Each interpretation is a full question that can be asked instead."""

    interpretations: list[str]


def _block_if(reason: str | None, question: str, sql: str) -> None:
    if reason:
        record("blocked", question, sql, reason=reason)
        raise QueryError(f"This query was blocked. {reason}")


def _run(conn: Connection, question: str, sql: str, schema: dict[str, dict[str, str]],
         ) -> tuple[str, pd.DataFrame, float, list[dict] | None]:
    """Check the SQL and run it. Return the SQL that ran, its result, the seconds it took and its plan."""
    _block_if(check_sql(sql, schema).message, question, sql)
    sql = limit_rows(sql)
    plan = None
    try:
        if GUARDRAILS["timeout"]:
            run_sql(conn, f"SET LOCAL statement_timeout = {int(QUERY_TIMEOUT_SECONDS * 1000)}")  # milliseconds
        if GUARDRAILS["scan"]:
            plan = run_sql(conn, f"EXPLAIN (FORMAT JSON) {sql}").scalar_one()
            _block_if(check_scan(plan), question, sql)
        start = perf_counter()
        result = run_sql(conn, sql)
        rows = [tuple(row) for row in result]
        seconds = perf_counter() - start
    except SQLAlchemyError as error:
        log.exception("Query failed: %s", sql)
        message = "That question produced a query that did not run. Try rewording it."
        if isinstance(getattr(error, "orig", None), QueryCanceled):
            message = "That query took too long and was stopped. Try a narrower question."
        record("failed", question, sql, reason=message)
        raise QueryError(message) from error
    record("ran", question, sql, rows=len(rows), seconds=round(seconds, 4))
    # dtype=object: otherwise a NULL turns whole numbers into decimals, such as 2 into 2.0
    return sql, pd.DataFrame(rows, columns=list(result.keys()), dtype=object), seconds, plan


def _ask_second(system: str, question: str, first: SQLReply, data: pd.DataFrame,
                schema: dict[str, dict[str, str]]) -> SecondVersion | None:
    """Let the other model answer the question too. None means not compared: the result is still shown."""
    try:
        # Never the same model: with the same prompt it would mostly repeat its own mistake.
        reply = generate_sql(system, question, skip=first._provider)
        if not reply.answerable:
            return SecondVersion(reply.sql, None, "A second model says that this database cannot answer the question.")
        with connect() as conn:
            sql, second, _, _ = _run(conn, question, reply.sql, schema)
        difference = find_difference(data, second)
    except Exception:
        log.exception("Multi-query validation failed")
        return None
    if difference and len(data) == len(second) == MAX_ROWS:
        return None  # both were cut, perhaps at different rows
    return SecondVersion(sql, second, difference)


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
        system = build_system_prompt(*context)
        reply = generate_sql(system, question)
        if not reply.answerable:
            raise QueryError("This database cannot answer that. Try a question about its music, customers or sales.")
        if len(reply.interpretations) > 1:  # a single one leaves nothing to choose
            # With the original question, because the LLM can drop a detail such as "5" when it rewrites one.
            return Clarification([f"{question} (meaning: {text})" for text in reply.interpretations])
        full_schema = get_schema(conn, include_hidden=True)
        generated_sql = reply.sql  # without the added row limit, which is not part of the question
        reply.sql, data, seconds, plan = _run(conn, question, reply.sql, full_schema)
        warnings = check_result(conn, generated_sql, data, full_schema)
    # After the connection is closed: the other LLM calls should not hold a transaction open.
    back_translation = back_translate(question, generated_sql, describe_schema(*context))
    second = _ask_second(system, question, reply, data, full_schema) if MULTI_QUERY else None
    confidence = score_confidence(generated_sql, full_schema, context[0], back_translation, warnings,
                                  None if second is None else second.difference is None)
    return Answer(reply, data, seconds, plan, back_translation, warnings, second, confidence)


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
        confidence = result.confidence
        print(f"Confidence: {confidence.score} of 100 (the model's own estimate: {reply.confidence:.0%})")
        for name, signal in confidence.signals.items():
            print(f"  {name.replace('_', ' ')}: {'not checked' if signal is None else f'{signal:.0%}'}")
        if confidence.low:
            print("WARNING: low confidence. This result may not answer your question.")
        if check := result.back_translation:
            print(f"The SQL answers: {check.question}")
            if check.verdict != "same":
                print(f"WARNING: {check.verdict} from your question. {'; '.join(check.differences)}")
        else:
            print("Meaning: not checked")
        if result.warnings is None:
            print("Result: not checked")
        for warning in result.warnings or []:
            print(f"WARNING: {warning}")
        if (second := result.second) and second.difference:
            print(f"WARNING: {second.difference}")
            if second.data is not None:
                print(f"Second version:\n{second.sql}\n{second.data.head(20).to_string(index=False)}\n")
        print(f"Tables: {', '.join(reply.tables)}\nColumns: {', '.join(reply.columns)}")
        rows = len(result.data)
        print(f"\n{result.data.head(20).to_string(index=False)}")
        print(f"({rows} rows{', first 20 shown' if rows > 20 else ''}, {result.seconds:.3f} seconds)")
        if rows == MAX_ROWS:
            print(f"Results stop at {MAX_ROWS} rows, so there may be more.")
