"""Loading, empty, clarification, blocked and error states."""
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from askdb.config import DB_NAME
from askdb.csv_files import CSVError
from askdb.db import connect, run_sql
from askdb.guardrails.report import CheckResult, GuardrailReport
from askdb.pipeline import InvalidQuestionError, LimitError, QueryError, UnavailableError
from components import database
from components.checklist import guardrails
from components.text import plain

DATABASE_DOWN = UnavailableError("The database is unavailable right now. Please try again in a minute.")


@st.cache_data(ttl=30, show_spinner=False)
def database_ready() -> bool:
    try:
        with connect() as conn:
            run_sql(conn, "SELECT 1")
        return True
    except SQLAlchemyError:
        return False


def header(title: str, text: str) -> None:
    with st.container(key="head"):
        with st.container(key="status", horizontal=True, horizontal_alignment="distribute",
                          vertical_alignment="center"):
            st.title(title, anchor=False, width="content")
            chosen = database.chosen()  # the import was found in this run, so only Chinook needs a check
            st.markdown(f":green[●] Connected to {database.NAMES[chosen].replace('Your', 'your')}"
                        if chosen != DB_NAME or database_ready() else ":red[■] Database offline", width="content")
        st.markdown(text)


def message(icon: str, title: str, text: str) -> None:
    with st.container(key="tint-message", horizontal_alignment="center"):
        st.markdown(icon, text_alignment="center")
        st.markdown(f"**{title}**", text_alignment="center")
        st.caption(text, text_alignment="center")


@contextmanager
def loading(text: str) -> Iterator[None]:
    """Shown for as long as the block inside it runs."""
    with st.container(key="tint-loading", horizontal_alignment="center"):
        with st.spinner(text, width="content"):
            yield


def clarification(interpretations: list[str], ask: Callable[[str], None]) -> None:
    with st.container(key="tint-clarification", horizontal_alignment="center"):
        st.markdown(":blue[:material/help:]", text_alignment="center")
        st.markdown("**This question has more than one meaning. Pick one:**", text_alignment="center")
        for number, text in enumerate(interpretations):
            st.button(plain(text), key=f"meaning-{number}", on_click=ask, args=[text])


def blocked(checks: list[CheckResult]) -> None:
    with st.container(key="tint-blocked", horizontal_alignment="center"):
        st.markdown(":red[:material/gpp_bad: **Query Blocked**]", text_alignment="center")
        st.markdown(plain(f"{GuardrailReport(checks).message} Nothing in the database changed."),
                    text_alignment="center")
    guardrails(checks)


def refused(problem: CSVError) -> None:
    with st.container(key="tint-blocked", horizontal_alignment="center"):
        st.markdown(":red[:material/gpp_bad: **Files refused**]", text_alignment="center")
        st.markdown(plain(f"{problem} Nothing was stored."), text_alignment="center")


def error(problem: Exception, retry: Callable[[], None]) -> None:
    title, _, rest = str(problem).partition(". ")
    if isinstance(problem, (LimitError, InvalidQuestionError)):
        key, icon = "tint-limit", ":material/schedule:" if isinstance(problem, LimitError) else ":material/edit:"
    else:
        key, icon = "tint-error", ":red[:material/warning:]"
    with st.container(key=key):
        with st.container(horizontal=True, vertical_alignment="center", wrap=False):
            st.markdown(icon, width="content")
            with st.container(gap=None):
                st.markdown(f"**{plain(title.rstrip('.'))}.**")
                if rest:
                    st.markdown(plain(rest))
        # A question that has no result gives the same reply again, so only the other errors get the button.
        if not isinstance(problem, QueryError) or isinstance(problem, UnavailableError):
            st.button("Try again", type="primary", on_click=retry)
