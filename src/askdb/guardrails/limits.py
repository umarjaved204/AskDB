"""Nesting limit and row limit."""
import sqlglot
from sqlglot import exp

from askdb.config import GUARDRAILS, MAX_NESTING, MAX_ROWS


def check_nesting(statement: exp.Expr) -> str | None:
    """Return why the SQL is blocked, or None. The outer query does not count as a level."""
    for select in statement.find_all(exp.Select):
        depth = 0
        while select := select.parent_select:
            depth += 1
        if depth > MAX_NESTING:
            return "The query is too complex. Try a simpler question."
    return None


def limit_rows(sql: str) -> str:
    """Return SQL that gives at most MAX_ROWS rows. SQL with a small enough limit is not changed."""
    if not GUARDRAILS["row_limit"]:
        return sql
    statement = sqlglot.parse(sql, dialect="postgres")[0]
    if not isinstance(statement, exp.Query):  # only possible when the statement check is off
        return sql
    limit = statement.args.get("limit")
    count = limit.expression if isinstance(limit, exp.Limit) else None
    if count is not None and count.is_int and int(count.name) <= MAX_ROWS:
        return sql
    if limit is None or (count is not None and count.is_int):
        statement.set("limit", exp.Limit(expression=exp.Literal.number(MAX_ROWS)))
    else:  # LIMIT ALL, a calculation or WITH TIES: the number is unknown, so limit it from outside
        statement = exp.select("*").from_(statement.subquery("q")).limit(MAX_ROWS)
    return statement.sql(dialect="postgres", pretty=True)
