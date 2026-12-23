"""Check: SELECT only, single statement."""
from sqlglot import exp

# Forbidden at any depth: PostgreSQL allows writes inside a WITH.
FORBIDDEN = (exp.DML, exp.DDL, exp.Into, exp.Lock, exp.Command)


def check_statement(statements: list[exp.Expr]) -> str | None:
    """Return why the SQL is blocked, or None."""
    if len(statements) != 1:
        return "Exactly one query can run at a time."
    # An allowlist, so a statement type nobody thought of is blocked too.
    if not isinstance(statements[0].unnest(), (exp.Select, exp.SetOperation)):
        return "Only queries that read data are allowed."
    if statements[0].find(*FORBIDDEN):
        return "Only queries that read data are allowed, without changing or locking it."
    return None
