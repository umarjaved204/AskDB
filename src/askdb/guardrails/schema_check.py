"""Checks: every table and column exists in the real schema, and no personal column is used."""
from sqlglot import exp
from sqlglot.errors import OptimizeError
from sqlglot.optimizer.qualify import qualify

from askdb.config import DB_NAME, HIDDEN_COLUMNS

Schema = dict[str, dict[str, str]]
SYSTEM_SCHEMAS = {"pg_catalog", "information_schema", "pg_toast"}


def _name(identifier: exp.Expr) -> str:
    """The name as PostgreSQL reads it: lower case unless quoted."""
    return identifier.name if identifier.args.get("quoted") else identifier.name.lower()


def _is_cte(table: exp.Table) -> bool:
    """Whether the name means a WITH query at this place, and not a real table."""
    if table.args.get("db"):
        return False
    node: exp.Expr = table
    while parent := node.parent:
        if isinstance(parent, exp.With):
            # Without RECURSIVE, a WITH query sees only the ones before it, and never itself.
            visible = parent.expressions if parent.recursive else parent.expressions[:node.index]
        else:
            with_ = parent.args.get("with_")
            visible = with_.expressions if with_ and with_ is not node else []
        if any(_name(cte.args["alias"].this) == _name(table.this) for cte in visible):
            return True
        node = parent
    return False


def _real_tables(node: exp.Expr) -> list[exp.Table]:
    """Tables named in the SQL, without WITH queries and functions in FROM."""
    return [table for table in node.find_all(exp.Table)
            if isinstance(table.this, exp.Identifier) and not _is_cte(table)]


def check_names(statement: exp.Expr, schema: Schema, database: str = DB_NAME) -> str | None:
    """Return why the SQL is blocked, or None. The schema must include the hidden columns."""
    for table in _real_tables(statement):
        name, db, catalog = _name(table.this), table.db.lower(), table.catalog.lower()
        if db in SYSTEM_SCHEMAS or name.startswith("pg_"):
            return "The query uses internal database tables, which are not allowed."
        if name not in schema or db not in ("", "public") or catalog not in ("", database):
            return "The query uses a table that does not exist in this database."
    try:
        qualify(statement.copy(), schema=schema, dialect="postgres")
    except OptimizeError:
        return "The query uses a column that does not exist in this database."
    return None


def _row_names(table: exp.Table, select: exp.Expr) -> set[str]:
    """Names that stand for the whole row: the table or its alias, and the alias of a join in brackets."""
    names = {table.alias_or_name.lower()}
    node = table.parent
    while node and node is not select:
        names.add(node.alias.lower())
        node = node.parent
    return names - {""}


def check_personal_columns(statement: exp.Expr, schema: Schema) -> str | None:
    """Return why the SQL is blocked, or None. Personal columns are blocked anywhere, not only in the output:
    a filter such as email LIKE 'a%' would let someone guess the values."""
    reason = "The query uses personal data, such as contact details, which is not available."
    # shortcut: any use of the name counts, so an alias like "AS phone" is blocked too; resolve it if that hurts.
    if any(identifier.name.lower() in HIDDEN_COLUMNS for identifier in statement.find_all(exp.Identifier)):
        return reason

    rows: dict[int, set[str]] = {}  # SELECT -> names in it that stand for a row with personal columns
    for table in _real_tables(statement):
        if not HIDDEN_COLUMNS.isdisjoint(schema.get(table.name.lower(), ())):
            select = table.parent_select
            rows.setdefault(id(select), set()).update(_row_names(table, select))
            if table.args.get("alias") and table.args["alias"].columns:
                return reason  # customer AS c(x1, x2, ...) renames the personal columns
    if not rows:
        return None

    for join in statement.find_all(exp.Join):
        if join.method.upper() == "NATURAL" and id(join.parent_select) in rows:
            return reason  # compares every shared column, personal ones included
    for star in statement.find_all(exp.Star):
        if not isinstance(star.parent, (exp.Count, exp.Column, exp.Dot)) and id(star.parent_select) in rows:
            return reason
    for column in statement.find_all(exp.Column):
        # c.* and a bare c both mean the whole row. A subquery can also use the rows of the queries around it.
        name = column.table if isinstance(column.this, exp.Star) else "" if column.table else column.name
        select = column.parent_select
        while name and select:
            if name.lower() in rows.get(id(select), ()):
                return reason
            select = select.parent_select
    return None
