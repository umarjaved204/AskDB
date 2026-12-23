"""Question to SQL to guardrails to run to result."""
import logging
import sqlite3
from contextlib import closing
from typing import NamedTuple

from askdb.db import connect, get_foreign_keys, get_schema
from askdb.llm import LLMError, generate_sql
from askdb.prompts import build_system_prompt

log = logging.getLogger(__name__)


class QueryError(Exception):
    """The SQL did not run. The message is safe to show in the UI."""


class Answer(NamedTuple):
    sql: str
    columns: list[str]
    rows: list[tuple]


def answer(question: str) -> Answer:
    """Turn the question into SQL, run it read-only and return the result."""
    with closing(connect()) as conn:
        sql = generate_sql(build_system_prompt(get_schema(conn), get_foreign_keys(conn)), question)
        # shortcut: unchecked SQL, no row limit or timeout; Stage 2 guardrails go here, before any UI.
        try:
            cursor = conn.execute(sql)
            rows = cursor.fetchall()
        except sqlite3.Error as error:
            log.exception("Query failed: %s", sql)
            raise QueryError("That question produced a query that did not run. Try rewording it.") from error
        return Answer(sql, [column[0] for column in cursor.description or ()], rows)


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
