"""Sanity checks on a result: does it look like what the question's data can give? They warn and never block."""
import logging
from collections.abc import Iterable, Iterator
from numbers import Number

import pandas as pd
import sqlglot
from sqlalchemy import Connection
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, traverse_scope

from askdb.config import MAX_NULL_SHARE
from askdb.db import run_sql
from askdb.guardrails.schema_check import Schema
from askdb.schema import get_primary_keys

log = logging.getLogger(__name__)

PrimaryKeys = dict[str, set[str]]

CHANGE_WORDS = ("growth", "change", "increase", "decrease", "difference")  # these can pass 100% or be negative


def _table(node: exp.Expr, scope: Scope, schema: Schema) -> exp.Table | None:
    """The one real table that every column in this part of the SQL comes from."""
    names = {column.table for column in node.find_all(exp.Column)}
    if len(names) != 1 or node.find(exp.Query):
        return None
    source = scope.sources.get(names.pop())
    return source if isinstance(source, exp.Table) and source.name in schema else None


def _ask_table(conn: Connection, table: exp.Table, *columns: exp.Expr | str) -> tuple:
    """Calculate the columns over the whole table, without the joins and filters of the query."""
    source = exp.alias_(exp.to_table(table.name), table.alias_or_name, table=True, quoted=True)
    query = exp.select(*columns, dialect="postgres").from_(source)
    return tuple(run_sql(conn, query.sql(dialect="postgres")).one())


def _keys(source: exp.Expr | Scope, primary_keys: PrimaryKeys) -> list[set[str]] | None:
    """Sets of columns that have at most one row per value. None: unknown, which never gives a warning."""
    if isinstance(source, exp.Table):
        return [primary_keys[source.name]] if primary_keys.get(source.name) else None
    select = source.expression
    if not isinstance(select, exp.Select):
        return None  # UNION, VALUES or a function
    limit, group, distinct = (select.args.get(name) for name in ("limit", "group", "distinct"))
    if isinstance(limit, exp.Limit) and limit.expression.name == "1":
        return [set()]  # one row
    if distinct and distinct.args.get("on"):
        return None
    names = {item.unalias().sql(): item.alias_or_name for item in select.selects}
    if group or distinct:
        parts = group.expressions if group else [item.unalias() for item in select.selects]
        # One part can stand for all of them: GROUP BY genre_id, name has one row per genre_id.
        single = [[part] for part in parts if isinstance(part, exp.Column)
                  and _follow(source, set(), {(part.table, part.name)}, primary_keys, parts)[1]]
        return [{names[part.sql()] for part in key} for key in [*single, parts]
                if all(part.sql() in names for part in key)]
    if any(aggregate.parent_select is select and not isinstance(aggregate.parent, (exp.Window, exp.Filter))
           for item in select.selects for aggregate in item.find_all(exp.AggFunc)):
        return [set()]  # a total: one row
    return [
        {names[exp.column(name, alias, quoted=True).sql()] for name in key}
        for alias, (_, inner) in source.selected_sources.items()
        if not _follow(source, {alias}, set(), primary_keys)[0]
        for key in _keys(inner, primary_keys) or []
        if all(exp.column(name, alias, quoted=True).sql() in names for name in key)
    ]


def _follow(scope: Scope, tables: set[str], fixed: set[tuple[str, str]], primary_keys: PrimaryKeys,
            parts: Iterable[exp.Expr] = ()) -> tuple[list[str], bool]:
    """Start from one row of these tables and follow the joins. Return the joined tables that can have many rows
    for it, and whether the parts have only one value."""
    sources = {alias: source for alias, (_, source) in scope.selected_sources.items()}
    keys = {alias: _keys(source, primary_keys) for alias, source in sources.items()}
    conditions = [join.args.get("on") for join in scope.expression.args.get("joins") or []]
    if where := scope.expression.args.get("where"):
        conditions.append(where.this)
    equal = [pair for condition in conditions if condition
             for part in (condition.flatten() if isinstance(condition, exp.And) else [condition])
             if isinstance(part, exp.EQ)
             for pair in ((part.left, part.right), (part.right, part.left))]
    tables, fixed = set(tables), set(fixed)

    def known(node: exp.Expr) -> bool:  # a table that is not in this SELECT belongs to the query around it
        return all(column.table in tables or column.table not in sources or (column.table, column.name) in fixed
                   for column in node.find_all(exp.Column))

    size = -1
    while size != len(tables) + len(fixed):
        size = len(tables) + len(fixed)
        fixed |= {(other.table, other.name) for side, other in equal if isinstance(other, exp.Column) and known(side)}
        tables |= {alias for alias in sources if any(
            all((alias, name) in fixed for name in key) for key in keys[alias] or [])}
    return [alias for alias in sources if alias not in tables and keys[alias] is not None], all(map(known, parts))


def _value_columns(node: exp.Expr) -> list[exp.Column]:
    """The columns that are added up or counted, without those that only decide which rows count."""
    return [column for column in node.find_all(exp.Column)
            if not isinstance(column.find_ancestor(exp.Predicate, exp.AggFunc), exp.Predicate)
            and not (isinstance(column.parent, exp.Case) and column.arg_key == "this")]


def _repeated(scope: Scope, columns: list[exp.Column], fixed: set[tuple[str, str]],
              primary_keys: PrimaryKeys) -> tuple[str, str] | None:
    """The table whose rows are repeated, and the tables that repeat them."""
    sources = {alias: source for alias, (_, source) in scope.selected_sources.items()}

    def label(aliases: Iterable[str]) -> str:
        return " and ".join(sorted({sources[a].name if isinstance(sources[a], exp.Table) else a for a in aliases}))

    tables = {column.table for column in columns} & set(sources)
    if not tables:
        return None
    if many := _follow(scope, tables, fixed, primary_keys)[0]:
        return label(tables), label(many)
    for column in columns:  # the rows may already be repeated inside a WITH query or subquery
        inner = sources.get(column.table)
        if not isinstance(inner, Scope) or not isinstance(inner.expression, exp.Select) or any(
                inner.expression.args.get(name) for name in ("group", "distinct")):
            continue
        items = {item.alias_or_name: item.unalias() for item in inner.expression.selects}
        item = items.get(column.name)
        if item is None or item.find(exp.AggFunc, exp.Window, exp.Query):
            continue
        inner_fixed = {(items[name].table, items[name].name) for alias, name in fixed
                       if alias == column.table and isinstance(items.get(name), exp.Column)}
        if found := _repeated(inner, _value_columns(item), inner_fixed, primary_keys):
            return found
    return None


def _aggregates(scope: Scope, primary_keys: PrimaryKeys) -> Iterator[str]:
    """SUM, AVG or COUNT of a table that is joined to one with many rows for each of its rows."""
    select = scope.expression
    if not isinstance(select, exp.Select) or any(join.method for join in select.args.get("joins") or []):
        return  # a NATURAL join does not name its columns
    group = select.args.get("group")
    # Within a group these have one value. JOIN ... USING turns a column into a COALESCE of both sides.
    fixed = {(column.table, column.name) for part in (group.expressions if group else [])
             if isinstance(part, (exp.Column, exp.Coalesce)) for column in part.find_all(exp.Column)}
    for node in scope.find_all(exp.Sum, exp.Avg, exp.Count):
        if isinstance(node.this, exp.Distinct) or node.this.find(exp.AggFunc):
            continue
        if columns := _value_columns(node):
            if found := _repeated(scope, columns, fixed, primary_keys):
                table, many = found
                yield (f"{node.key.upper()} may use rows of {table} more than once, "
                       f"because {many} can have many rows for each of them.")
        elif scope.selected_sources and all(
                _follow(scope, {alias}, fixed, primary_keys)[0] for alias in scope.selected_sources):
            # COUNT(*) counts the rows of the most detailed table. Here no table is the most detailed one.
            yield f"{node.key.upper()} may use rows more than once, because the joined tables repeat each other's rows."


def _date_ranges(conn: Connection, scope: Scope, schema: Schema) -> Iterator[str]:
    """A date filter that no row passes, such as a year without data."""
    where = scope.expression.args.get("where")
    if not where:
        return
    filters: dict[tuple[str, str], list[exp.Expr]] = {}
    for part in where.this.flatten() if isinstance(where.this, exp.And) else [where.this]:
        names = {(column.table, column.name) for column in part.find_all(exp.Column)}
        table = _table(part, scope, schema)
        if table is None or len(names) != 1 or part.find(exp.Is):
            continue
        [(alias, name)] = names
        if schema[table.name].get(name, "").startswith(("DATE", "TIMESTAMP")):
            filters.setdefault((alias, name), []).append(part)
    for (alias, name), parts in filters.items():
        column = exp.column(name, alias, quoted=True)
        first, last, matches = _ask_table(
            conn, scope.sources[alias], exp.Min(this=column), exp.Max(this=column.copy()),
            exp.Filter(this=exp.Count(this=exp.Star()), expression=exp.Where(this=exp.and_(*parts))))
        if first and not matches:
            yield (f"No {name} matches the dates in the query. "
                   f"The data runs from {first:%Y-%m-%d} to {last:%Y-%m-%d}.")


def _percentages(data: pd.DataFrame) -> Iterator[str]:
    for position, name in enumerate(map(str, data.columns)):
        words = name.lower()
        if not ("percent" in words or "pct" in words) or any(word in words for word in CHANGE_WORDS):
            continue
        if any(isinstance(value, Number) and not 0 <= value <= 100 for value in data.iloc[:, position].dropna()):
            yield f"{name} has a percentage below 0 or above 100."


def _nulls(statement: exp.Expr, data: pd.DataFrame) -> Iterator[str]:
    if any(isinstance(test.expression, exp.Null) and not test.args.get("negate") and test.find_ancestor(exp.Where)
           for test in statement.find_all(exp.Is)):
        return  # the query looks for empty values
    for position, name in enumerate(data.columns):
        share = data.iloc[:, position].isna().mean()
        if share > MAX_NULL_SHARE:  # False for a result without rows
            yield f"{share:.0%} of the values in {name} are empty."


def check_result(conn: Connection, sql: str, data: pd.DataFrame, schema: Schema) -> list[str] | None:
    """Return a warning for each thing that looks wrong. None means not checked: the result is still shown.
    The SQL has passed the guardrails, and the schema is the full one."""
    try:
        # Names the table of every column and writes out each *, so a WITH query's columns are known.
        statement = qualify(sqlglot.parse(sql, dialect="postgres")[0], schema=schema, dialect="postgres")
        scopes = traverse_scope(statement)  # every SELECT, also in WITH queries and subqueries
        primary_keys = get_primary_keys(conn)
        return list(dict.fromkeys([
            *(warning for scope in scopes for warning in _aggregates(scope, primary_keys)),
            *(warning for scope in scopes for warning in _date_ranges(conn, scope, schema)),
            *_percentages(data),
            *_nulls(statement, data),
        ]))
    except Exception:
        log.exception("Sanity checks failed")
        return None
