"""Store the user's CSV files in their own database. One import at a time: a new one replaces the old one.
Values of the files are never logged, also not as part of a database error."""
import json
import logging
import os
from typing import NamedTuple
from uuid import uuid4

import psycopg
from psycopg import sql
from sqlalchemy import Connection

from askdb.config import (
    DB_CONNECT_TIMEOUT_SECONDS, DB_HOST, DB_PORT, IMPORT_DB_NAME, IMPORT_LOCK_TIMEOUT_SECONDS, PERSONAL_NAMES,
    PERSONAL_WORDS,
)
from askdb.csv_files import Table
from askdb.db import connect, run_sql  # also loads .env

log = logging.getLogger(__name__)

SCHEMA = "public"  # where questions look for tables; the tests use another one
MAX_KEY_BYTES = 2000  # PostgreSQL cannot index much longer values


class ImportFailed(Exception):
    """Nothing changed. The message is safe to show in the UI."""


class Link(NamedTuple):
    table: str
    column: str
    referred_table: str
    referred_column: str


class Import(NamedTuple):
    id: str
    unconfirmed: list[Link]  # links that the data does not prove; the others are foreign keys


def is_set_up() -> bool:
    return all(os.getenv(name) for name in ("IMPORT_WRITER_DB_PASSWORD", "IMPORT_READONLY_DB_PASSWORD"))


def _connect() -> psycopg.Connection:
    """As the role that can write. Only for this module."""
    return psycopg.connect(
        host=DB_HOST, port=DB_PORT, dbname=IMPORT_DB_NAME, user="askdb_import_writer",
        password=os.getenv("IMPORT_WRITER_DB_PASSWORD"), connect_timeout=DB_CONNECT_TIMEOUT_SECONDS)


def current() -> Import | None:
    """The stored import, or None. Raises SQLAlchemyError when the database cannot be reached."""
    with connect(IMPORT_DB_NAME) as conn:
        return read_import(conn)


def read_import(conn: Connection) -> Import | None:
    comment = run_sql(conn, "SELECT obj_description(oid, 'pg_namespace') FROM pg_namespace "
                            f"WHERE nspname = '{SCHEMA}'").scalar_one_or_none()
    if not comment or not comment.startswith("{"):  # PostgreSQL has a comment of its own on a new database
        return None
    details = json.loads(comment)
    return Import(details["id"], [Link(*link) for link in details["unconfirmed"]])


def looks_personal(column: str) -> bool:
    """By its name only. Mistakes are possible in both directions, so the user has the last word."""
    return (not PERSONAL_WORDS.isdisjoint(column.split("_"))
            or any(name in column.replace("_", "") for name in PERSONAL_NAMES))


def leave_out(tables: list[Table], columns: dict[str, list[str]]) -> list[Table]:
    """The tables without these columns. A table without any column left is dropped."""
    kept = []
    for table in tables:
        keep = [i for i, column in enumerate(table.columns) if column.name not in columns.get(table.name, [])]
        if keep:
            kept.append(Table(table.name, table.filename, [table.columns[i] for i in keep],
                              [[row[i] for i in keep] for row in table.rows]))
    return kept


def suggest_links(tables: list[Table]) -> list[Link]:
    """Guess from the names: orders.customer_id refers to customers.id, or to the one table where customer_id
    is unique."""
    def values(table: Table, column: str) -> list[str | None]:
        index = [c.name for c in table.columns].index(column)
        return [row[index] for row in table.rows]

    def is_key(table: Table, column: str) -> bool:
        found = values(table, column)
        return None not in found and len(set(found)) == len(found)

    links = []
    for table in tables:
        for column in (c.name for c in table.columns if c.name.endswith("_id")):
            word = column.removesuffix("_id")
            by_name, by_values = [], []
            for other in tables:
                if other is table:
                    continue
                names = {c.name for c in other.columns}
                if other.name in (word, f"{word}s", f"{word}es", f"{word[:-1]}ies") and names & {column, "id"}:
                    by_name.append(Link(table.name, column, other.name, column if column in names else "id"))
                elif column in names and is_key(other, column) and not is_key(table, column):
                    by_values.append(Link(table.name, column, other.name, column))
            found = by_name or by_values
            if len(found) == 1:
                links += found
    return links


def _holds(conn: psycopg.Connection, link: Link) -> bool:
    """Whether the data allows a foreign key. Asked first, because the error of a failed one contains values,
    and PostgreSQL writes it to its own log."""
    parent, key = sql.Identifier(link.referred_table), sql.Identifier(link.referred_column)
    [is_key] = conn.execute(sql.SQL(
        "SELECT count(*) = count(DISTINCT {key}) AND coalesce(max(octet_length({key}::text)), 0) <= {limit} "
        "FROM {parent}").format(key=key, parent=parent, limit=MAX_KEY_BYTES)).fetchone()
    if not is_key:
        return False
    [all_exist] = conn.execute(sql.SQL(
        "SELECT NOT EXISTS (SELECT FROM {child} AS c WHERE c.{column} IS NOT NULL "
        "AND NOT EXISTS (SELECT FROM {parent} AS p WHERE p.{key} = c.{column}))").format(
        child=sql.Identifier(link.table), column=sql.Identifier(link.column), parent=parent, key=key)).fetchone()
    return all_exist


def _add_links(conn: psycopg.Connection, tables: list[Table], links: list[Link]) -> list[Link]:
    """Add a foreign key for each link that holds. Return the others."""
    types = {(table.name, column.name): column.type for table in tables for column in table.columns}
    keys: dict[str, set[str]] = {}
    unconfirmed = []
    for link in dict.fromkeys(links):
        if types[link[:2]] != types[link[2:]] or not _holds(conn, link):
            unconfirmed.append(link)
            continue
        parent, key = sql.Identifier(link.referred_table), sql.Identifier(link.referred_column)
        known = keys.setdefault(link.referred_table, set())
        if link.referred_column not in known:
            # A table has only one primary key.
            add = "ALTER COLUMN {key} SET NOT NULL, ADD UNIQUE ({key})" if known else "ADD PRIMARY KEY ({key})"
            conn.execute(sql.SQL("ALTER TABLE {parent} " + add).format(parent=parent, key=key))
            known.add(link.referred_column)
        conn.execute(sql.SQL("ALTER TABLE {} ADD FOREIGN KEY ({}) REFERENCES {} ({})").format(
            sql.Identifier(link.table), sql.Identifier(link.column), parent, key))
    return unconfirmed


def _load(conn: psycopg.Connection, table: Table) -> None:
    name = sql.Identifier(table.name)
    # The types are the ones of csv_files.TYPES, never text from a file.
    columns = sql.SQL(", ").join(
        sql.SQL("{} {}").format(sql.Identifier(column.name), sql.SQL(column.type)) for column in table.columns)
    conn.execute(sql.SQL("CREATE TABLE {} ({})").format(name, columns))
    with conn.cursor().copy(sql.SQL("COPY {} FROM STDIN").format(name)) as copy:
        for row in table.rows:
            copy.write_row(row)
    conn.execute(sql.SQL("ANALYZE {}").format(name))


def _check_owner(conn: psycopg.Connection, marker: str) -> None:
    """Refuse when the stored import has an id without this marker."""
    [comment] = conn.execute("SELECT obj_description(to_regnamespace(%s), 'pg_namespace')", [SCHEMA]).fetchone()
    if comment and comment.startswith("{") and not json.loads(comment)["id"].startswith(marker):
        raise ImportFailed("Another import is stored, so nothing was changed.")


def _replace(tables: list[Table], links: list[Link], marker: str) -> Import | None:
    """Swap everything that is stored for these tables, in one transaction: any error leaves the old import."""
    if not is_set_up():
        raise ImportFailed("CSV import is not set up. The README explains how.")
    schema, new = sql.Identifier(SCHEMA), sql.Identifier(f"{SCHEMA}_new")
    made = None
    try:
        with _connect() as conn:  # commits at the end, or rolls back
            # The swap waits for questions that are still reading the old tables, but not forever.
            conn.execute(sql.SQL("SET LOCAL lock_timeout = {}").format(IMPORT_LOCK_TIMEOUT_SECONDS * 1000))
            conn.execute("SELECT pg_advisory_xact_lock(1)")  # one import at a time, also from two tabs
            _check_owner(conn, marker)
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(new))
            conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(new))
            for table in tables:
                _load(conn, table)
            if tables:
                made = Import(f"{marker}{uuid4().hex}", _add_links(conn, tables, links))
                conn.execute(sql.SQL("COMMENT ON SCHEMA {} IS {}").format(new, json.dumps(made._asdict())))
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(schema))
            conn.execute(sql.SQL("ALTER SCHEMA {} RENAME TO {}").format(new, schema))
    except psycopg.Error as error:
        # Not the message: it can contain values of the files.
        log.error("The import could not be changed: %s %s", type(error).__name__, error.sqlstate)
        raise ImportFailed("The database could not save this change, so nothing was changed. "
                           "Please try again in a minute.") from None
    return made


def store(tables: list[Table], links: list[Link], marker: str = "") -> Import:
    """Store all tables, or none. The links are between columns of these tables. With a marker, the id starts with it,
    and only an import with the same marker is replaced."""
    if not tables:
        raise ImportFailed("Please choose at least one file.")
    return _replace(tables, links, marker)


def delete(marker: str = "") -> None:
    """Remove every imported table. With a marker, only when the id of the import starts with it."""
    _replace([], [], marker)
