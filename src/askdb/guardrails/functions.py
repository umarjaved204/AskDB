"""Check: no function that reaches outside the query, such as files, settings or SQL passed as text."""
from sqlglot import exp

from askdb.config import DENIED_FUNCTION_PREFIXES, DENIED_FUNCTIONS


def check_functions(statement: exp.Expr) -> str | None:
    """Return why the SQL is blocked, or None. A schema prefix and quotes do not change the match."""
    for function in statement.find_all(exp.Func):
        names = [function.name] if isinstance(function, exp.Anonymous) else function.sql_names()
        for name in map(str.lower, names):
            if name in DENIED_FUNCTIONS or name.startswith(DENIED_FUNCTION_PREFIXES):
                return "The query uses a database function that is not allowed."
    return None
