"""Question to SQL to guardrails to run to sanity checks and back-translation and
a second SQL version to result with a confidence score."""
import logging
from datetime import date, time
from decimal import Decimal
from math import isfinite
from time import perf_counter
from typing import NamedTuple

import pandas as pd
from psycopg.errors import QueryCanceled
from sqlalchemy import Connection
from sqlalchemy.exc import SQLAlchemyError

from askdb.config import (
    DB_NAME, FILTER_TOP_TABLES, GUARDRAILS, HISTORY_ROWS, MAX_QUESTION_LENGTH, MAX_ROWS, MAX_SCANNED_ROWS, MAX_SCANNED_ROWS_IMPORT,
    MAX_SQL_LENGTH, MULTI_QUERY, QUERY_TIMEOUT_SECONDS,
)
from askdb.db import connect, run_sql
from askdb.generate import SQLReply, generate_sql
from askdb.guardrails.audit import record
from askdb.guardrails.explain_cost import check_scan
from askdb.guardrails.limits import limit_rows
from askdb.guardrails.report import CheckResult, GuardrailReport, check_sql
from askdb.imports import read_import
from askdb.llm import LLMError
from askdb.prompts import build_import_prompt, build_system_prompt, describe_import, describe_schema
from askdb.ratelimit import count_question, count_session_question
from askdb.schema import get_foreign_keys, get_sample_values, get_schema
from askdb.schema_filter import filter_schema
from askdb.validation.backtranslate import BackTranslation, back_translate
from askdb.validation.confidence import Confidence, score_confidence
from askdb.validation.multi_query import SecondVersion, find_difference
from askdb.validation.sanity import check_result

log = logging.getLogger(__name__)


class QueryError(Exception):
    """The question has no result. The message is safe to show in the UI."""

    status = "error"


class InvalidQuestionError(QueryError):
    """The question or the edited SQL is empty or too long."""


class BlockedError(QueryError):
    """A guardrail stopped the SQL."""

    status = "blocked"

    def __init__(self, message: str, guardrails: list[CheckResult]):
        super().__init__(message)
        self.guardrails = guardrails


class LimitError(QueryError):
    """The questions of this session or of today are used up."""

    status = "limit_reached"


class UnavailableError(QueryError):
    """The database cannot be reached."""

    status = "unavailable"


class Answer(NamedTuple):
    reply: SQLReply  # its SQL is what ran, with the row limit
    data: pd.DataFrame  # its length is the row count
    seconds: float
    plan: list[dict] | None  # EXPLAIN (FORMAT JSON) output; None when the scan rule is off
    back_translation: BackTranslation | None  # None: not checked, because the LLM failed
    warnings: list[str] | None  # from the sanity checks; None: not checked
    second: SecondVersion | None  # None: not compared, because it is off, failed or was blocked
    confidence: Confidence
    guardrails: list[CheckResult]  # every check, in the order of a blocked query


class Edited(NamedTuple):
    """The result of SQL that the user edited. No LLM saw it, so it has no explanation and no confidence score."""

    sql: str  # what ran, with the row limit
    data: pd.DataFrame
    seconds: float
    warnings: list[str] | None  # from the sanity checks; None: not checked
    guardrails: list[CheckResult]


class Clarification(NamedTuple):
    """The question is ambiguous. Each interpretation is a full question that can be asked instead."""

    interpretations: list[str]


def to_records(data: pd.DataFrame) -> dict[str, list]:
    """Columns and rows with values that JSON can hold."""
    def plain(value):
        if isinstance(value, Decimal):
            value = int(value) if value.is_finite() and value == value.to_integral_value() else float(value)
        if isinstance(value, float) and not isfinite(value):
            return str(value)  # NaN and Infinity are not valid JSON
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, (list, tuple)):
            return [plain(item) for item in value]
        return value.isoformat() if isinstance(value, (date, time)) else str(value)
    return {"columns": list(data.columns), "rows": [[plain(value) for value in row] for row in data.to_numpy()]}


def _block_if_failed(checks: dict[str, CheckResult], question: str, sql: str, **tags) -> None:
    report = GuardrailReport(list(checks.values()))
    if not report.passed:
        record("blocked", question, sql, reason=report.message, **tags)
        raise BlockedError(f"This query was blocked. {report.message}", report.results)


def _run(conn: Connection, question: str, sql: str, schema: dict[str, dict[str, str]],
         source: str, session_id: str | None = None,
         ) -> tuple[str, pd.DataFrame, float, list[dict] | None, list[CheckResult]]:
    """Check the SQL and run it. Return the SQL that ran, its result, the seconds it took, its plan and the checks.
    With a session id, the log line also keeps the first rows, for the history of that session.
    Never those of an import."""
    is_import = conn.engine.url.database != DB_NAME
    tags = {"source": source} | ({"session_id": session_id} if session_id else {})
    checks = {result.name: result for result in check_sql(sql, schema, conn.engine.url.database).results}
    for name in ("row_limit", "scan", "read_only"):  # read_only has no off switch
        checks[name] = CheckResult(name, None, "Not checked." if GUARDRAILS.get(name, True) else "Switched off.")
    _block_if_failed(checks, question, sql, **tags)
    sql = limit_rows(sql)
    if GUARDRAILS["row_limit"]:
        checks["row_limit"] = CheckResult("row_limit", True)
    plan = None
    try:
        read_only = run_sql(conn, "SHOW transaction_read_only").scalar_one() == "on"
        checks["read_only"] = CheckResult(
            "read_only", read_only, "" if read_only else "The database connection is not read-only.")
        _block_if_failed(checks, question, sql, **tags)
        if GUARDRAILS["timeout"]:
            run_sql(conn, f"SET LOCAL statement_timeout = {int(QUERY_TIMEOUT_SECONDS * 1000)}")  # milliseconds
        if GUARDRAILS["scan"]:
            plan = run_sql(conn, f"EXPLAIN (FORMAT JSON) {sql}").scalar_one()
            reason = check_scan(plan, MAX_SCANNED_ROWS_IMPORT if is_import else MAX_SCANNED_ROWS)
            checks["scan"] = CheckResult("scan", reason is None, reason or "")
            _block_if_failed(checks, question, sql, **tags)
        start = perf_counter()
        result = run_sql(conn, sql)
        rows = [tuple(row) for row in result]
        seconds = perf_counter() - start
    except SQLAlchemyError as error:
        log.exception("Query failed: %s", sql)
        message = ("That SQL did not run. Check it and try again." if source == "edited"
                   else "That question produced a query that did not run. Try rewording it.")
        if isinstance(getattr(error, "orig", None), QueryCanceled):
            message = "That query took too long and was stopped. Try a narrower one."
        record("failed", question, sql, reason=message, **tags)
        raise QueryError(message) from error
    # dtype=object: otherwise a NULL turns whole numbers into decimals, such as 2 into 2.0
    data = pd.DataFrame(rows, columns=list(result.keys()), dtype=object)
    if session_id and not is_import:
        tags["result"] = to_records(data.head(HISTORY_ROWS))
    record("ran", question, sql, rows=len(rows), seconds=round(seconds, 4), **tags)
    return sql, data, seconds, plan, list(checks.values())


def _ask_second(system: str, question: str, first: SQLReply, data: pd.DataFrame,
                schema: dict[str, dict[str, str]], database: str) -> SecondVersion | None:
    """Let the other model answer the question too. None means not compared: the result is still shown."""
    try:
        # Never the same model: with the same prompt it would mostly repeat its own mistake.
        reply = generate_sql(system, question, skip=first._provider)
        if not reply.answerable:
            return SecondVersion(reply.sql, None, "A second model says that this database cannot answer the question.")
        with connect(database) as conn:
            sql, second, *_ = _run(conn, question, reply.sql, schema, "second_version")
        difference = find_difference(data, second)
    except Exception:
        log.exception("Multi-query validation failed")
        return None
    if difference and len(data) == len(second) == MAX_ROWS:
        return None  # both were cut, perhaps at different rows
    return SecondVersion(sql, second, difference)


def _open_connection(database: str) -> Connection:
    try:
        return connect(database)
    except SQLAlchemyError as error:
        log.exception("Database connection failed")
        raise UnavailableError("The database is unavailable right now. Please try again in a minute.") from error


def _get_full_schema(conn: Connection, database: str) -> dict[str, dict[str, str]]:
    """With the hidden columns."""
    schema = get_schema(conn, include_hidden=True)
    if not schema and database != DB_NAME:
        raise QueryError("There is no import yet. Import your CSV files first.")
    return schema


def _get_context(conn: Connection, question: str, database: str) -> tuple[dict, list, dict | list]:
    """What the prompts say about the database: the tables, their joins, and Chinook's sample values or the
    unconfirmed links of an import. Values from an import never go to a model."""
    if database == DB_NAME:
        context = get_schema(conn), get_foreign_keys(conn), get_sample_values(conn)
        try:
            return filter_schema(question, *context)
        except Exception:  # for example, the model could not be downloaded: the whole schema works too
            log.exception("Schema filter failed, using the whole schema")
            return context
    schema, keys = _get_full_schema(conn, database), get_foreign_keys(conn)
    made = read_import(conn)
    unconfirmed = made.unconfirmed if made else []
    if len(schema) > FILTER_TOP_TABLES:
        try:
            schema, *_ = filter_schema(question, schema, keys + unconfirmed, {}, {})
        except Exception:
            log.exception("Schema filter failed, using the whole schema")
    return (schema, *([key for key in links if key[0] in schema and key[2] in schema] for links in (keys, unconfirmed)))


def run_edited(question: str, sql: str, database: str = DB_NAME) -> Edited:
    """Run SQL that the user edited, with the same guardrails and sanity checks. The question is only for the log."""
    sql = sql.strip()
    if not sql:
        raise InvalidQuestionError("Please type some SQL.")
    if len(sql) > MAX_SQL_LENGTH:
        raise InvalidQuestionError(f"That SQL is too long. Please use at most {MAX_SQL_LENGTH} characters.")
    with _open_connection(database) as conn:
        schema = _get_full_schema(conn, database)
        ran, data, seconds, _, guardrails = _run(conn, question, sql, schema, "edited")
        return Edited(ran, data, seconds, check_result(conn, sql, data, schema), guardrails)


def answer(question: str, session_id: str | None = None, database: str = DB_NAME) -> Answer | Clarification:
    """Turn the question into SQL, run it read-only and return the result. Ambiguous questions are not run."""
    question = question.strip()
    if not question:
        raise InvalidQuestionError("Please type a question.")
    if len(question) > MAX_QUESTION_LENGTH:
        raise InvalidQuestionError(f"That question is too long. Please use at most {MAX_QUESTION_LENGTH} characters.")
    with _open_connection(database) as conn:
        context = _get_context(conn, question, database)
        system = (build_system_prompt if database == DB_NAME else build_import_prompt)(*context)
        # The session first: a refused question should not use up the daily limit. No session: the terminal and the eval.
        if session_id and not count_session_question(session_id):
            raise LimitError("You have asked a lot of questions in a short time. Please try again in a few minutes.")
        if not count_question():
            raise LimitError("The daily limit of questions is reached. It resets at midnight UTC.")
        reply = generate_sql(system, question)
        if not reply.answerable:
            raise QueryError(
                "This database cannot answer that. Try a question about its music, customers or sales."
                if database == DB_NAME else
                "Your imported files cannot answer that. Try a question about the tables and columns in them.")
        if len(reply.interpretations) > 1:  # a single one leaves nothing to choose
            # With the original question, because the LLM can drop a detail such as "5" when it rewrites one.
            return Clarification([f"{question} (meaning: {text})" for text in reply.interpretations])
        full_schema = _get_full_schema(conn, database)
        generated_sql = reply.sql  # without the added row limit, which is not part of the question
        reply.sql, data, seconds, plan, guardrails = _run(
            conn, question, reply.sql, full_schema, "question", session_id)
        warnings = check_result(conn, generated_sql, data, full_schema)
    # After the connection is closed: the other LLM calls should not hold a transaction open.
    described = (describe_schema if database == DB_NAME else describe_import)(*context)
    back_translation = back_translate(question, generated_sql, described, database)
    second = _ask_second(system, question, reply, data, full_schema, database) if MULTI_QUERY else None
    confidence = score_confidence(generated_sql, full_schema, context[0], back_translation, warnings,
                                  None if second is None else second.difference is None)
    return Answer(reply, data, seconds, plan, back_translation, warnings, second, confidence, guardrails)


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
