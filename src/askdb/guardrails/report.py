"""GuardrailReport: one pass/fail per check."""
import logging
from typing import NamedTuple

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from askdb.config import DB_NAME, GUARDRAILS
from askdb.guardrails.functions import check_functions
from askdb.guardrails.limits import check_nesting
from askdb.guardrails.schema_check import Schema, check_names, check_personal_columns
from askdb.guardrails.statement import check_statement

log = logging.getLogger(__name__)


class CheckResult(NamedTuple):
    name: str
    passed: bool | None  # None: switched off, or not reached because the statement check failed
    reason: str = ""  # safe to show in the UI


class GuardrailReport(NamedTuple):
    results: list[CheckResult]

    @property
    def passed(self) -> bool:
        return all(result.passed is not False for result in self.results)

    @property
    def message(self) -> str:
        """The first reason for a block, safe to show in the UI. Empty when nothing is blocked."""
        return next((result.reason for result in self.results if result.passed is False), "")


def check_sql(sql: str, schema: Schema, database: str = DB_NAME) -> GuardrailReport:
    """Check SQL before it runs. The schema is the full one, with hidden columns."""
    names = ["statement", "names", "functions", "personal_columns", "nesting"]
    if database != DB_NAME:  # the hidden names are Chinook's; from their own files, users keep the columns they want
        names.remove("personal_columns")
    try:
        # A comment after the last semicolon is parsed as an empty statement.
        statements = [s for s in sqlglot.parse(sql, dialect="postgres") if s and not isinstance(s, exp.Semicolon)]
    except (SqlglotError, RecursionError):  # blocked even when the statement check is off: nothing can be checked
        return GuardrailReport([CheckResult("statement", False, "The query could not be understood."),
                                *(CheckResult(name, None, "Not checked.") for name in names[1:])])

    def each(check, *args) -> str | None:
        return next((reason for statement in statements if (reason := check(statement, *args))), None)

    checks = {
        "statement": lambda: check_statement(statements),
        "names": lambda: each(check_names, schema, database),
        "functions": lambda: each(check_functions),
        "personal_columns": lambda: each(check_personal_columns, schema),
        "nesting": lambda: each(check_nesting),
    }
    results: list[CheckResult] = []
    for name in names:
        if not GUARDRAILS[name]:
            results.append(CheckResult(name, None, "Switched off."))
        elif results and results[0].passed is False:
            results.append(CheckResult(name, None, "Not checked."))
        else:
            try:
                reason = checks[name]()
            except Exception:  # a check that breaks must block, never let the query through
                log.exception("Guardrail check failed: %s", name)
                reason = "The query could not be checked."
            results.append(CheckResult(name, reason is None, reason or ""))
    return GuardrailReport(results)
