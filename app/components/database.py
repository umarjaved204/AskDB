"""Which database the pages use: Chinook, or the user's own files."""
import logging

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from askdb import imports
from askdb.config import DB_NAME, IMPORT_DB_NAME

log = logging.getLogger(__name__)

NAMES = {DB_NAME: "Chinook", IMPORT_DB_NAME: "Your files"}


def chosen() -> str:
    return st.session_state.get("chosen_database", DB_NAME)


def import_id() -> str | None:
    """Of the chosen database; None: Chinook. Read before anything is asked, so results never get a newer id."""
    return st.session_state.get("import_id") if chosen() == IMPORT_DB_NAME else None


def clear_result() -> None:
    """The result on the page belongs to the database that was chosen before. It stays in the session history."""
    for key in ("asked", "edited", "outcome", "editing", "editor"):
        st.session_state.pop(key, None)
    st.session_state.question = ""


def choose(database: str) -> None:
    """Only from a button callback or before the choice is on the page."""
    if chosen() != database:
        clear_result()
    st.session_state.chosen_database = database


def refresh() -> bool:
    """At the start of every run: look for the import, which another tab can change. Return whether there is one."""
    made = None
    if imports.is_set_up():
        try:
            made = imports.current()
        except SQLAlchemyError:
            log.exception("Could not read the import")
    st.session_state.import_id = made.id if made else None
    if not made:
        choose(DB_NAME)
    return made is not None
