"""The Import Data page, on the real database in a schema of its own, so that a real import is not touched."""
import os
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError
from streamlit.testing.v1 import AppTest

import askdb.db
from add_import_passwords import NAMES
from askdb import imports
from askdb.config import DB_NAME, IMPORT_DB_NAME
from askdb.db import run_sql
from askdb.schema import get_foreign_keys, get_schema

APP = Path(__file__).parents[1] / "app"
SCHEMA = "askdb_test_page"
needs_import = pytest.mark.skipif(not all(os.getenv(name) for name in NAMES), reason="CSV import is not set up")
CUSTOMERS = ("customers.csv", b"id,name,E-Mail\n1,Ann,ann@example.com\n2,Bob,\n", "text/csv")
ORDERS = ("orders.csv", b"id,customer_id\n10,1\n11,2\n", "text/csv")


@pytest.fixture
def database(monkeypatch):
    """The real import database, with the schema of these tests. Returns what is stored."""
    real = askdb.db.connect

    def connect(name=DB_NAME):
        conn = real(name)
        if name == IMPORT_DB_NAME:
            run_sql(conn, f"SET search_path TO {SCHEMA}")
        return conn

    def drop():
        with imports._connect() as conn:
            conn.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")

    def stored():
        with connect(IMPORT_DB_NAME) as conn:
            return {table: list(columns) for table, columns in get_schema(conn, True).items()}, get_foreign_keys(conn)
    monkeypatch.setattr(imports, "SCHEMA", SCHEMA)
    monkeypatch.setattr(imports, "connect", connect)
    monkeypatch.setattr(askdb.db, "connect", connect)
    drop()
    yield stored
    drop()


def open_page():
    page = AppTest.from_file(str(APP / "streamlit_app.py"), default_timeout=30).run()
    page.switch_page("import_data.py").run()
    assert not page.exception
    return page


def texts(page):
    return " ".join(item.value for item in [*page.markdown, *page.caption, *page.success]).replace("\\", "")


def click(page, label):
    next(button for button in page.button if button.label == label).click()
    page.run()
    assert not page.exception


def labels(page):
    return [button.label for button in page.button]


def upload(page, *files):
    page.file_uploader[0].set_value(list(files)).run()
    assert not page.exception


def test_not_set_up(monkeypatch):
    monkeypatch.setattr(imports, "is_set_up", lambda: False)
    page = open_page()
    assert "CSV import is not set up." in texts(page) and not page.file_uploader


def test_the_database_is_down(monkeypatch):
    def fail(*args):
        raise OperationalError("secret_detail", None, Exception("secret_detail"))
    monkeypatch.setattr(imports, "is_set_up", lambda: True)
    monkeypatch.setattr(imports, "connect", fail)
    page = AppTest.from_file(str(APP / "streamlit_app.py"), default_timeout=30).run()
    monkeypatch.setattr(askdb.db, "connect", fail)
    page.switch_page("import_data.py").run()
    assert not page.exception and "The database is unavailable right now." in texts(page)
    assert "secret_detail" not in texts(page) and not page.file_uploader


@needs_import
def test_upload_check_import_ask_replace_and_delete(database, monkeypatch):
    monkeypatch.delenv("LLM_CACHE", raising=False)
    page = open_page()
    assert "No import yet" in texts(page) and "Stored import" not in texts(page)

    upload(page, CUSTOMERS, ORDERS)
    assert page.multiselect[0].value == ["e_mail"] and page.multiselect[1].value == []
    shown = page.dataframe[0].value
    assert shown["Column"].tolist() == ["id", "name", "e_mail"] and shown["Stored"].tolist() == [True, True, False]
    assert shown["Type"].tolist() == ["Whole number", "Text", "Text"]
    assert shown["Name in the file"].tolist() == ["id", "name", "E-Mail"]
    assert [box.label.replace("\\", "") for box in page.checkbox] == ["orders.customer_id → customers.id"]
    assert database() == ({}, [])  # nothing is stored before the click

    click(page, "Import")
    link = ("orders", "customer_id", "customers", "id")
    assert database() == ({"customers": ["id", "name"], "orders": ["id", "customer_id"]}, [link])
    assert "Your files are imported." in texts(page) and ":green-badge[Link]" in texts(page)
    assert not page.multiselect and "preview" not in page.session_state  # the values are not kept in memory

    upload(page, ("songs.csv", b"id\n7\n", "text/csv"))
    click(page, "Import")
    assert "Replace the stored import" in texts(page) and "logs/queries.jsonl" in texts(page)
    assert "llm_cache" not in texts(page) and list(database()[0]) == ["customers", "orders"]
    click(page, "Cancel")
    assert "Replace now" not in labels(page) and page.multiselect
    click(page, "Import")
    click(page, "Replace now")
    assert database() == ({"songs": ["id"]}, [])

    click(page, "Ask about your files")
    assert page.radio(key="chosen_database").value == IMPORT_DB_NAME and "Connected to your files" in texts(page)
    page.switch_page("schema_explorer.py").run()
    assert "songs" in [item.value for item in page.subheader] and "Columns that you left out were never stored." in texts(page)

    monkeypatch.setenv("LLM_CACHE", "1")
    page.switch_page("import_data.py").run()
    click(page, "Delete import")
    assert "logs/queries.jsonl" in texts(page) and "logs/llm_cache" in texts(page) and list(database()[0]) == ["songs"]
    click(page, "Delete now")
    assert database() == ({}, []) and "The import was deleted." in texts(page) and "No import yet" in texts(page)
    assert "Connected to Chinook" in texts(page) and not page.radio
    page.switch_page("schema_explorer.py").run()
    assert len(page.radio[0].options) == 11


@needs_import
def test_left_out_columns_and_links(database):
    page = open_page()
    upload(page, CUSTOMERS, ORDERS)
    page.checkbox[0].uncheck().run()
    page.multiselect[0].set_value([]).run()
    click(page, "Import")
    assert database() == ({"customers": ["id", "name", "e_mail"], "orders": ["id", "customer_id"]}, [])

    upload(page, CUSTOMERS, ORDERS)
    page.multiselect[0].set_value(["id"]).run()
    assert not page.checkbox  # one side of the link is gone
    page.multiselect[0].set_value(["id", "name", "e_mail"]).run()
    assert "this file will not be stored" in texts(page)
    page.multiselect[1].set_value(["id", "customer_id"]).run()
    assert next(button for button in page.button if button.label == "Import").disabled


@needs_import
def test_an_import_from_another_tab_is_not_replaced_without_a_question(database):
    first, second = open_page(), open_page()
    upload(first, ORDERS)
    upload(second, CUSTOMERS)
    click(second, "Import")
    click(first, "Import")
    assert "Replace the stored import" in texts(first) and list(database()[0]) == ["customers"]


@needs_import
def test_refused_files_store_nothing(database):
    page = open_page()
    upload(page, CUSTOMERS, ("![x](y).csv", b"id\n", "text/csv"))
    assert "Files refused" in texts(page) and "Nothing was stored." in texts(page)
    assert "![x](" not in " ".join(item.value for item in page.markdown)
    assert not page.multiselect and "Import" not in labels(page) and database() == ({}, [])


@needs_import
def test_a_failed_import_can_be_tried_again(database, monkeypatch):
    store = imports.store

    def fail(*args):
        raise imports.ImportFailed("The database could not save this change, so nothing was changed. Please try again.")
    monkeypatch.setattr(imports, "store", fail)
    page = open_page()
    upload(page, ORDERS)
    click(page, "Import")
    assert "nothing was changed" in texts(page) and page.multiselect and database() == ({}, [])
    monkeypatch.setattr(imports, "store", store)
    click(page, "Try again")
    click(page, "Import")
    assert list(database()[0]) == ["orders"]


@needs_import
def test_unconfirmed_links_are_called_that(database):
    page = open_page()
    upload(page, CUSTOMERS, ("orders.csv", b"id,customer_id\n10,9\n", "text/csv"))
    click(page, "Import")
    assert ":orange-badge[Unconfirmed link] orders.customer_id → customers.id" in texts(page)
    click(page, "Ask about your files")
    page.switch_page("schema_explorer.py").run()
    assert ":orange-badge[Unconfirmed link]" in texts(page)


@pytest.mark.parametrize("name, personal", [
    ("e_mail", True), ("emailaddress", True), ("billing_address", True), ("first_name", True), ("mobile_no", True),
    ("birth_date", True), ("zip", True), ("dob", True), ("name", False), ("product_name", False), ("zipped", False),
    ("country", False), ("id", False),
])
def test_names_that_look_personal(name, personal):
    assert imports.looks_personal(name) is personal
