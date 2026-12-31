"""Storing an import: all files or none, links, and nothing left after deleting. The database tests need the import
roles. They use a schema of their own, so that a real import is not touched."""
import json
import logging
import os

import psycopg
import pytest

from add_import_passwords import NAMES
from askdb import csv_files, imports, pipeline
from askdb.config import IMPORT_DB_NAME
from askdb.csv_files import read_files
from askdb.db import connect, run_sql
from askdb.guardrails import audit
from askdb.imports import ImportFailed, Link
from askdb.schema import get_foreign_keys, get_primary_keys, get_schema

needs_import = pytest.mark.skipif(not all(os.getenv(name) for name in NAMES), reason="CSV import is not set up")
SCHEMA = "askdb_test_import"
LINK = Link("orders", "customer_id", "customers", "id")


def files(**contents):
    return read_files([(f"{name}.csv", text.encode()) for name, text in contents.items()])


def shop(customers="id,name\n1,Ann\n2,Bob\n", orders="id,customer_id\n10,1\n11,1\n12,\n"):
    return files(customers=customers, orders=orders)


def read_connection(database=IMPORT_DB_NAME):
    """As the pipeline connects, but to the schema of the tests."""
    conn = connect(database)
    run_sql(conn, f"SET search_path TO {SCHEMA}")
    return conn


def rows(sql):
    with read_connection() as conn:
        return [tuple(row) for row in run_sql(conn, sql)]


@pytest.fixture
def store(monkeypatch):
    monkeypatch.setattr(imports, "SCHEMA", SCHEMA)
    with imports._connect() as conn:
        conn.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    yield imports.store
    with imports._connect() as conn:
        conn.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")


@needs_import
def test_values_and_types_are_stored(store):
    text = ('n,price,day,at,ok,note,empty\n'
            '1,2.50,2024-02-29,2024-03-04T10:00,TRUE,"a\tb\\N ""c""\nd",\n'
            ',,,,,,\n')
    made = store(files(things=text), [])
    assert imports.current() == made and made.unconfirmed == []
    assert rows("SELECT n, price::text, day::text, at::text, ok, note, empty FROM things ORDER BY n") == [
        (1, "2.50", "2024-02-29", "2024-03-04 10:00:00", True, 'a\tb\\N "c"\nd', None), (None,) * 7]
    with read_connection() as conn:
        assert get_schema(conn)["things"] == {
            "n": "BIGINT", "price": "NUMERIC", "day": "DATE", "at": "TIMESTAMP", "ok": "BOOLEAN", "note": "TEXT",
            "empty": "TEXT"}


@needs_import
def test_untrusted_names_are_only_names(store):
    [table] = files(x="id\n1\n")
    table.name, table.columns[0].name = 'x"; DROP SCHEMA public; --', 'i"d%s{}'
    store([table], [])
    with read_connection() as conn:
        assert get_schema(conn) == {table.name: {table.columns[0].name: "BIGINT"}}


@needs_import
def test_a_new_import_replaces_the_old_one(store):
    first, second = store(shop(), []), store(files(songs="id\n7\n"), [])
    assert first.id != second.id and imports.current() == second
    with read_connection() as conn:
        assert list(get_schema(conn)) == ["songs"]


@needs_import
def test_a_failed_import_leaves_the_earlier_one_and_logs_no_values(store, caplog):
    first = store(shop(), [LINK])
    broken = files(good="id\n1\n", bad="id\n1\n")
    broken[1].rows.append(["secret value"])  # cannot happen with a file that csv_files read
    with caplog.at_level(logging.DEBUG), pytest.raises(ImportFailed) as error:
        store(broken, [])
    assert "secret" not in caplog.text + str(error.value) and error.value.__suppress_context__
    assert imports.current() == first
    assert rows("SELECT name FROM customers ORDER BY id") == [("Ann",), ("Bob",)]


@needs_import
def test_a_link_that_holds_becomes_a_foreign_key(store):
    assert store(shop(), [LINK, LINK]).unconfirmed == []
    with read_connection() as conn:
        assert get_foreign_keys(conn) == [tuple(LINK)]
        assert get_primary_keys(conn)["customers"] == {"id"}


@needs_import
@pytest.mark.parametrize("changed", [
    {"customers": "id,name\n1,Ann\n1,Bob\n"},  # not unique
    {"customers": "id,name\n1,Ann\n,Bob\n"},  # an empty value
    {"orders": "id,customer_id\n10,1\n11,3\n"},  # a customer that does not exist
    {"orders": "id,customer_id\n10,A1\n"},  # another type
    {"customers": f"id,name\n{'a' * 3000},Ann\n", "orders": f"id,customer_id\n1,{'a' * 3000}\n"},  # too long to index
])
def test_a_link_that_does_not_hold_stays_unconfirmed(store, changed):
    assert store(shop(**changed), [LINK]).unconfirmed == [LINK]
    assert imports.current().unconfirmed == [LINK]
    with read_connection() as conn:
        assert get_foreign_keys(conn) == []


@needs_import
def test_links_to_two_columns_of_one_table(store):
    tables = files(customers="id,code\n1,A\n2,B\n", orders="customer_id,code\n1,B\n")
    links = [LINK, Link("orders", "code", "customers", "code")]
    assert store(tables, links).unconfirmed == []
    with read_connection() as conn:
        assert sorted(get_foreign_keys(conn)) == sorted(map(tuple, links))


@needs_import
def test_nothing_is_left_after_deleting(store, monkeypatch):
    monkeypatch.setattr(pipeline, "connect", read_connection)
    store(shop(customers="id,name\n1,Zanzibar\n"), [])
    assert pipeline.run_edited("Who?", "SELECT name FROM customers", IMPORT_DB_NAME).data["name"][0] == "Zanzibar"
    imports.delete()
    assert imports.current() is None
    with read_connection() as conn:
        assert get_schema(conn) == {}
        # In any schema, also a temporary one that was left behind.
        assert run_sql(conn, "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = relnamespace "
                             f"WHERE nspname LIKE '{SCHEMA}%'").scalar_one() == 0
    log = audit.AUDIT_LOG.read_text(encoding="utf-8")
    assert "FROM customers" in log and "Zanzibar" not in log
    imports.delete()  # deleting nothing is not an error


@needs_import
def test_scan_limit_on_the_largest_import(store, monkeypatch):
    monkeypatch.setattr(pipeline, "connect", read_connection)
    numbers = range(1, csv_files.MAX_IMPORT_ROWS + 1)
    size = len(numbers)
    store(files(
        customers="id,country\n" + "".join(f"{n},{n % 50}\n" for n in numbers),
        orders="id,customer_id\n" + "".join(f"{n},{n * 7 % size + 1}\n" for n in numbers),
        items="order_id,price\n" + "".join(f"{n * 3 % size + 1},{n % 90}.5\n" for n in numbers),
    ), [LINK, Link("items", "order_id", "orders", "id")])
    joined = "FROM items i JOIN orders o ON o.id = i.order_id JOIN customers c ON c.id = o.customer_id"
    for sql in (f"SELECT c.country, SUM(i.price) {joined} GROUP BY c.country ORDER BY 2 DESC",
                f"SELECT c.id, SUM(i.price) {joined} GROUP BY c.id ORDER BY 2 DESC"):
        assert len(pipeline.run_edited("q", sql, IMPORT_DB_NAME).data)
    for sql in ("SELECT COUNT(*) FROM customers a, orders b",
                "SELECT COUNT(*) FROM customers a JOIN orders b ON a.id < b.id",
                "SELECT COUNT(*) FROM customers a JOIN customers b ON a.country = b.country"):
        with pytest.raises(pipeline.BlockedError, match="too much data"):
            pipeline.run_edited("q", sql, IMPORT_DB_NAME)


def test_without_passwords_the_import_is_not_set_up(monkeypatch):
    monkeypatch.delenv(NAMES[0], raising=False)
    assert not imports.is_set_up()
    with pytest.raises(ImportFailed, match="not set up"):
        imports.store(shop(), [])


def test_an_import_needs_a_file():
    with pytest.raises(ImportFailed, match="at least one"):
        imports.store([], [])


def test_the_database_is_down(monkeypatch):
    for name in NAMES:
        monkeypatch.setenv(name, "x")
    def refuse(*args, **kwargs):
        raise psycopg.OperationalError("password=secret")
    monkeypatch.setattr(psycopg, "connect", refuse)
    with pytest.raises(ImportFailed) as error:
        imports.delete()
    assert "secret" not in str(error.value)


@pytest.mark.parametrize("contents, links", [
    ({"customers": "id\n1\n", "orders": "id,customer_id\n1,1\n"}, [LINK]),
    ({"category": "id\n1\n", "categories": "x\n1\n", "songs": "category_id\n1\n"},
     [Link("songs", "category_id", "category", "id")]),
    # The same name in both: the table where it is unique is the one referred to.
    ({"people": "person_id\n1\n2\n", "visits": "person_id\n1\n1\n"}, [Link("visits", "person_id", "people", "person_id")]),
    # A table with a matching name wins over another one where the column is unique too.
    ({"orders": "order_id\n1\n2\n", "bills": "order_id\n1\n2\n", "items": "order_id\n1\n1\n"},
     [Link("bills", "order_id", "orders", "order_id"), Link("items", "order_id", "orders", "order_id")]),
    ({"a": "person_id\n1\n2\n", "b": "person_id\n1\n2\n"}, []),  # no way to tell the direction
    ({"a": "x_id\n1\n", "b": "x_id\n2\n", "c": "x_id\n1\n1\n"}, []),  # two candidates
    ({"customers": "id,name\n1,a\n", "songs": "id,name\n1,a\n"}, []),
])
def test_suggested_links(contents, links):
    assert imports.suggest_links(files(**contents)) == links
