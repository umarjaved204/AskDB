"""Import Data: upload CSV files, check what was read, then store or delete them."""
import logging
import os

import pandas as pd
import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from askdb import imports
from askdb.config import (
    IMPORT_DB_NAME, MAX_IMPORT_BYTES, MAX_IMPORT_COLUMNS, MAX_IMPORT_FILES, MAX_IMPORT_ROWS,
)
from askdb.csv_files import CSVError, Table, read_files
from askdb.db import connect
from askdb.schema import get_foreign_keys, get_schema
from components import database, states
from components.text import plain

log = logging.getLogger(__name__)

TYPES = {"bigint": "Whole number", "numeric": "Decimal", "date": "Date", "timestamp": "Date and time",
         "boolean": "True or false", "text": "Text"}
MAX_EXAMPLE = 60  # characters


def start(action: str) -> None:
    """Button callback: the run that follows does it. The other actions are only questions on the page."""
    st.session_state.import_action = action


def count(number: int, word: str) -> str:
    return f"{number:,} {word}{'' if number == 1 else 's'}"


def link_text(link: imports.Link) -> str:
    return plain(f"{link.table}.{link.column} → {link.referred_table}.{link.referred_column}")


def what_stays() -> str:
    """Said before anything is deleted."""
    kept = ["your questions and the SQL, in logs/queries.jsonl, which can contain values from the files"]
    if os.getenv("LLM_CACHE") == "1":
        kept.append("the saved replies of the AI models, in logs/llm_cache")
    return (f"This stays on this computer: {'; and '.join(kept)}. "
            "Another open tab can show old results until it is used again or closed.")


def confirm(action: str, title: str, label: str) -> None:
    with st.container(key="tint-limit"):
        st.markdown(f":material/warning: **{title}**")
        st.markdown(plain(what_stays()))
        with st.container(horizontal=True):
            st.button(label, type="primary", key="confirm", on_click=start, args=[action])
            st.button("Cancel", on_click=start, args=[""])


def run(action, text: str) -> bool:
    """Do it, with the loading state on the page. Return whether it worked."""
    place = st.empty()
    problem = None
    with place.container(), states.loading(text):
        try:
            action()
        except imports.ImportFailed as error:
            problem = error
    place.empty()
    if problem:
        states.error(problem, lambda: None)  # the button only runs the page again; everything is still filled in
    return problem is None


def forget_upload() -> None:
    st.session_state.pop("preview", None)
    st.session_state.upload = st.session_state.get("upload", 0) + 1  # a new, empty upload field


def finish(notice: str) -> None:
    st.session_state.import_action = ""
    st.session_state.import_notice = notice
    st.rerun()  # the sidebar shows the new choice of databases


def show_stored(schema: dict, foreign_keys: list, unconfirmed: list[imports.Link], action: str) -> None:
    with st.container(key="card-stored"):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown("**Stored import**", width="content")
            st.badge("Ready", color="green")
        st.markdown(" ".join(f":gray-badge[{plain(table)} • {count(len(columns), 'column')}]" for table, columns in schema.items()))
        for key in foreign_keys:
            st.markdown(f":green-badge[Link] {link_text(imports.Link(*key))}")
        for link in unconfirmed:
            st.markdown(f":orange-badge[Unconfirmed link] {link_text(link)}")
        if unconfirmed:
            st.caption("The data does not prove an unconfirmed link: values are missing, repeated or of another type.")
        with st.container(horizontal=True):
            if st.button("Ask about your files", type="primary", icon=":material/terminal:",
                         on_click=database.choose, args=[IMPORT_DB_NAME]):
                st.switch_page("workspace.py")
            st.button("Delete import", icon=":material/delete:", on_click=start, args=["ask delete"])
    if action == "ask delete":
        confirm("delete", "Delete all imported tables?", "Delete now")
    if action == "delete" and run(imports.delete, "Deleting the import."):
        finish("The import was deleted.")


def read_upload(uploads: list) -> tuple[list[Table], list[imports.Link]] | CSVError:
    """The tables and the suggested links. Kept between runs, because reading large files takes a while."""
    ids = [upload.file_id for upload in uploads]
    if st.session_state.get("preview", [None])[0] != ids:
        place = st.empty()
        with place.container(), states.loading("Reading your files and finding the column types."):
            try:
                tables = read_files([(upload.name, upload.getvalue()) for upload in uploads])
                found = tables, imports.suggest_links(tables)
            except CSVError as error:
                found = error
        place.empty()
        st.session_state.preview = ids, found
    return st.session_state.preview[1]


def choose_columns(number: int, table: Table) -> list[str]:
    """Show one file. Return the columns to leave out."""
    with st.container(key=f"card-file-{number}"):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f":material/table: **{plain(table.name)}**", width="content")
            st.caption(plain(f"{table.filename} • {count(len(table.rows), 'row')}"), width="content")
        names = [column.name for column in table.columns]
        left_out = st.multiselect(
            "Columns to leave out", names, default=[name for name in names if imports.looks_personal(name)],
            key=f"left-out-{st.session_state.get('upload', 0)}-{number}-{table.name}",
            placeholder="None: every column is stored")
        st.dataframe(pd.DataFrame([{
            "Stored": column.name not in left_out,
            "Column": column.name,
            "Name in the file": column.header,
            "Type": TYPES[column.type],
            "Example": next((row[i][:MAX_EXAMPLE] for row in table.rows if row[i] is not None), ""),
        } for i, column in enumerate(table.columns)]), hide_index=True)
        if len(left_out) == len(names):
            st.caption("Every column is left out, so this file will not be stored.")
    return left_out


def show_preview(tables: list[Table], suggested: list[imports.Link], stored: bool, action: str) -> None:
    st.markdown("**Check your files**")
    st.caption("Columns that you leave out are never stored. Names that look personal are left out already, but only "
               "common English ones are found, so check the list.")
    left_out = {table.name: choose_columns(number, table) for number, table in enumerate(tables)}
    kept = {(table.name, column.name) for table in tables for column in table.columns
            if column.name not in left_out[table.name]}
    links = []
    if possible := [link for link in suggested if link[:2] in kept and link[2:] in kept]:
        with st.container(key="card-links"):
            st.markdown("**Links between the files**")
            st.caption("Guessed from the names. Keep the ones that are right.")
            links = [link for link in possible if st.checkbox(link_text(link), value=True, key=f"link-{'-'.join(link)}")]
    st.button("Import", type="primary", icon=":material/upload:", disabled=not kept, on_click=start,
              args=["import"])
    if action == "import":  # decided now, because another tab can have stored an import since the button was shown
        action = "ask replace" if stored else "store"
    if action == "ask replace":
        confirm("store", "Replace the stored import with these files?", "Replace now")
    if action == "store" and kept and run(
            lambda: imports.store(imports.leave_out(tables, left_out), links), "Storing your files."):
        forget_upload()
        finish("Your files are imported.")


states.header("Import Data", "Ask questions about your own CSV files.")
if not imports.is_set_up():
    states.message(":gray[:material/lock:]", "CSV import is not set up.",
                   "It needs two passwords. The README explains how, under Database for the CSV import.")
    st.stop()

action = st.session_state.pop("import_action", "")
if notice := st.session_state.pop("import_notice", ""):
    st.success(notice, icon=":material/check_circle:")
with st.container(key="body"):
    try:
        with connect(IMPORT_DB_NAME) as conn:
            made = imports.read_import(conn)
            tables, keys = (get_schema(conn, include_hidden=True), get_foreign_keys(conn)) if made else ({}, [])
    except SQLAlchemyError:
        log.exception("Could not read the import")
        states.error(states.DATABASE_DOWN, lambda: None)
        st.stop()
    if made:
        show_stored(tables, keys, made.unconfirmed, action)

    with st.container(key="card-upload"):
        st.markdown("**Import new files**" if made else "**Upload your files**")
        uploads = st.file_uploader(
            "CSV files", type="csv", accept_multiple_files=True, key=f"upload-{st.session_state.get('upload', 0)}")
        st.caption(f"UTF-8, with column names in the first line. At most {MAX_IMPORT_FILES} files and "
                   f"{MAX_IMPORT_BYTES // 1024 ** 2} MB together, {MAX_IMPORT_ROWS:,} rows and {MAX_IMPORT_COLUMNS} "
                   "columns per file. The files stay on this computer. Only table names, column names, types and links "
                   "go to the AI service with a question, never values from the files.")
    if uploads:
        found = read_upload(uploads)
        if isinstance(found, CSVError):
            states.refused(found)
        else:
            show_preview(*found, made is not None, action)
    else:
        st.session_state.pop("preview", None)
        if not made:
            states.message(":gray[:material/upload_file:]", "No import yet", "Choose one or more CSV files to start.")
