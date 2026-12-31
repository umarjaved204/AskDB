"""Schema Explorer: the tables and columns that questions can be about."""
import logging

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from askdb.config import DB_NAME
from askdb.db import connect
from askdb.imports import read_import
from askdb.schema import get_foreign_keys, get_primary_keys, get_schema
from components import database, states
from components.text import plain

log = logging.getLogger(__name__)


@st.cache_data(ttl=300, show_spinner=False)
def load(name: str, import_id: str | None) -> tuple[dict, list, dict, list]:
    """The last part is the unconfirmed links. The id is only for the cache: a deleted import is never shown."""
    with connect(name) as conn:
        made = None if name == DB_NAME else read_import(conn)
        return (get_schema(conn, include_hidden=name != DB_NAME), get_foreign_keys(conn), get_primary_keys(conn),
                made.unconfirmed if made else [])


def details(table: str, columns: dict[str, str], foreign_keys: list, primary_keys: set[str],
            unconfirmed: list) -> None:
    with st.container(key="card-table", height="stretch"):
        st.subheader(plain(table), anchor=False)
        with st.container(key="card-columns"):
            st.markdown("**Columns:**")
            for column, kind in columns.items():
                with st.container(horizontal=True, vertical_alignment="center", wrap=False):
                    st.markdown(f":gray-badge[{plain(column)}]", width=130)
                    key = " :green-badge[PK]" if column in primary_keys else ""
                    st.markdown(f":gray-badge[{plain(kind.lower())}]{key}", width="content")
        related = {other if table == source else source
                   for source, _, other, _ in foreign_keys if table in (source, other)}
        st.markdown("**Related tables:** " + (" ".join(
            f":blue-badge[{plain(name)}{' (itself)' if name == table else ''}]" for name in sorted(related)) or "none"))
        for link in unconfirmed:
            if table in (link[0], link[2]):
                st.markdown(f":orange-badge[Unconfirmed link] {plain('{}.{} → {}.{}'.format(*link))}")
        with st.container(key="explanation", horizontal=True, wrap=False):
            st.markdown(":blue[:material/lock:]", width="content")
            st.markdown("Personal columns are hidden." if database.chosen() == DB_NAME
                        else "Columns that you left out were never stored.")


states.header("Schema Explorer", "Explore the database structure.")
body = st.container(key="body").empty()
try:
    with body.container(), states.loading("Reading the database structure."):
        schema, foreign_keys, primary_keys, unconfirmed = load(database.chosen(), database.import_id())
except SQLAlchemyError:
    log.exception("Could not read the schema")
    with body.container():
        states.error(states.DATABASE_DOWN, load.clear)
    st.stop()

with body.container():
    search = st.text_input("Search tables", placeholder="Search tables...", icon=":material/search:",
                           label_visibility="collapsed", live=True, key="search").strip().lower()
    found = [table for table in schema if search in table]
    if not found:
        states.message(":gray[:material/search_off:]", "No table matches.", "Try a different name.")
    else:
        left, right = st.columns([2, 3])
        with left, st.container(key="card-tables", height="stretch"):
            chosen = st.radio("Tables", found, format_func=lambda table: f":material/table: {plain(table)}",
                              label_visibility="collapsed")
        with right:
            details(chosen, schema[chosen], foreign_keys, primary_keys.get(chosen, set()), unconfirmed)
