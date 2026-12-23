"""Question to SQL to guardrails to run to result."""
import logging
from typing import NamedTuple

from sqlalchemy.exc import SQLAlchemyError

from askdb.db import connect, run_sql
from askdb.llm import LLMError, generate_sql
from askdb.prompts import build_system_prompt
from askdb.schema import get_foreign_keys, get_sample_values, get_schema

log = logging.getLogger(__name__)


class QueryError(Exception):
    """The database gave no result. The message is safe to show in the UI."""


class Answer(NamedTuple):
    sql: str
    columns: list[str]
    rows: list[tuple]


def answer(question: str) -> Answer:
    """Turn the question into SQL, run it read-only and return the result."""
    try:
        conn = connect()
    except SQLAlchemyError as error:
        log.exception("Database connection failed")
        raise QueryError("The database is unavailable right now. Please try again in a minute.") from error
    with conn:
        system = build_system_prompt(get_schema(conn), get_foreign_keys(conn), get_sample_values(conn))
        sql = generate_sql(system, question)
        # shortcut: unchecked SQL, no row limit or timeout; Stage 2 guardrails go here, before any UI.
        try:
            result = run_sql(conn, sql)
            rows = [tuple(row) for row in result]
        except SQLAlchemyError as error:
            log.exception("Query failed: %s", sql)
            raise QueryError("That question produced a query that did not run. Try rewording it.") from error
        return Answer(sql, list(result.keys()), rows)


if __name__ == "__main__":  # ask in the terminal: python -m askdb.pipeline
    while question := input("\nQuestion (Enter to quit): ").strip():
        try:
            result = answer(question)
        except (LLMError, QueryError) as error:
            print(error)
            continue
        print(f"\n{result.sql}\n\n{' | '.join(result.columns)}")
        for row in result.rows[:20]:
            print(" | ".join(map(str, row)))
        print(f"({len(result.rows)} rows, first 20 shown)" if len(result.rows) > 20 else f"({len(result.rows)} rows)")
