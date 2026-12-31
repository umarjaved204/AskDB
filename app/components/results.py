"""The SQL and its editor, the explanation and the results table."""
from collections.abc import Callable

import pandas as pd
import streamlit as st

from askdb.config import MAX_ROWS, MAX_SQL_LENGTH
from askdb.pipeline import to_records
from askdb.validation.multi_query import SecondVersion
from components import states


def sql(text: str, edited: bool, edit: Callable[[str], None]) -> None:
    with st.container(key="sql", height="stretch"):
        with st.container(key="sql-head", horizontal=True, vertical_alignment="center"):
            st.markdown(f":material/code:**{'SQL' if edited else 'Generated SQL'}**", width="content")
            if edited:
                with st.container(key="sql-edited", width="content"):
                    st.badge("Edited by you", color="blue")
            else:
                st.badge("PostgreSQL", color="green")
        st.code(text, language="sql", line_numbers=True)
        with st.container(key="sql-foot"):
            st.button("Edit SQL", icon=":material/edit:", on_click=edit, args=[text])


def editor(run: Callable[[], None], cancel: Callable[[], None] | None) -> None:
    """The text is kept in st.session_state.editing, because Streamlit forgets an input that is not on the page."""
    st.session_state.setdefault("editor", st.session_state.editing)
    with st.container(key="sql", height="stretch"):
        with st.container(key="sql-head", horizontal=True, vertical_alignment="center"):
            st.markdown(":material/edit:**Edit SQL**", width="content")
        st.session_state.editing = st.text_area(
            "SQL to run", key="editor", height="content", max_chars=MAX_SQL_LENGTH, label_visibility="collapsed")
        if cancel:
            st.caption("Not run yet. The checks and the result on this page are for the SQL before your edit.")
        with st.container(key="sql-foot", horizontal=True):
            st.button("Run edited SQL", type="primary", icon=":material/play_arrow:", shortcut="Ctrl+Enter",
                      on_click=run)
            if cancel:
                st.button("Cancel", on_click=cancel)


def explanation(text: str) -> None:
    with st.container(key="explanation", horizontal=True, wrap=False):
        st.markdown(":blue[:material/info:]", width="content")
        st.text(text)  # not st.info: Markdown turns an address into a link, even when it is escaped


def to_table(data: pd.DataFrame) -> pd.DataFrame:
    """Real number types, so that columns sort by value. Column names must be unique to be shown."""
    names: list[str] = []
    for name in data.columns:
        unique, number = str(name), 2
        while unique in names:
            unique, number = f"{name} ({number})", number + 1
        names.append(unique)
    return pd.DataFrame(to_records(data)["rows"], columns=names).convert_dtypes()


def _returned(rows: int) -> str:
    return f"{rows} {'row' if rows == 1 else 'rows'} returned"


def _heading(rows: int, seconds: float) -> None:
    with st.container(key="results-head", horizontal=True, vertical_alignment="center"):
        st.markdown(":material/bar_chart:**Query Results**", width="content")
        st.badge("Success", color="green")
        st.caption(f"{_returned(rows)} • {seconds:.3f}s", width="content")


def to_csv(shown: pd.DataFrame) -> bytes:
    """Text that a spreadsheet would run as a formula gets a quote in front. Numbers such as -5 stay numbers."""
    def safe(value):
        return f"'{value}" if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")) else value
    return shown.astype(object).map(safe).rename(columns=safe).to_csv(index=False).encode("utf-8-sig")


def _export(shown: pd.DataFrame) -> None:
    with st.container(key="export", horizontal_alignment="right"):
        st.download_button("Export CSV", to_csv(shown), "askdb-results.csv",
                           "text/csv", icon=":material/download:", on_click="ignore")


def _grid(shown: pd.DataFrame) -> None:
    st.dataframe(shown, hide_index=True, column_config={
        name: st.column_config.Column(alignment="left") for name in shown.columns})
    if len(shown) == MAX_ROWS:
        st.caption(f"Results stop at {MAX_ROWS} rows, so there may be more.")


def table(data: pd.DataFrame, seconds: float) -> None:
    rows = len(data)
    shown = to_table(data)
    if not rows:
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            _heading(rows, seconds)
            _export(shown)
        states.message(":gray[:material/table_chart:]", "No rows match.", "Try a different question.")
        return
    left, right = st.columns([19, 6])
    with left, st.container(key="card-results", height="stretch"):
        _heading(rows, seconds)
        _grid(shown)
    with right, st.container(key="card-export", height="stretch"):
        _export(shown)
        with st.container(key="tint-done", height="stretch", horizontal_alignment="center"):
            st.markdown(":blue[:material/database:]", text_alignment="center")
            st.markdown("**Query executed successfully!**", text_alignment="center")
            st.markdown("It ran read-only, after the guardrail checks.", text_alignment="center")


def two_tables(data: pd.DataFrame, seconds: float, second: SecondVersion) -> None:
    """Both results, when the two models disagree."""
    left, middle, right = st.columns([19, 19, 12])
    with left, st.container(key="card-first", height="stretch"):
        shown = to_table(data)
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.markdown("**Result (SQL v1)**", width="content")
            _export(shown)
        st.caption(f"{_returned(len(data))} • {seconds:.3f}s")
        _grid(shown)
    with middle, st.container(key="card-second", height="stretch"):
        st.markdown("**Result (SQL v2)**")
        if second.data is None:
            st.caption("No result")
        else:
            st.caption(_returned(len(second.data)))
            _grid(to_table(second.data))
            with st.expander("Show SQL v2"):
                st.code(second.sql, language="sql", wrap_lines=True)
    with right, st.container(key="tint-differ", height="stretch"):
        st.markdown("**The two SQL versions disagree.**")
        st.text(second.difference)
        st.markdown("Two AI models each wrote SQL for your question. Check which one fits it.")


def feedback(subject: str, chosen: bool | None, failed: bool, mark: Callable[[bool], None]) -> None:
    """chosen is the saved mark; None: not marked yet."""
    with st.container(key="feedback", horizontal=True, vertical_alignment="center"):
        st.markdown(f"**Is {subject} correct?**", width="content")
        for label, icon, correct in (("Correct", ":material/thumb_up:", True),
                                     ("Incorrect", ":material/thumb_down:", False)):
            st.button(label, icon=icon, key=f"feedback-{label.lower()}", on_click=mark, args=[correct],
                      type="primary" if chosen is correct else "secondary")
        if failed:
            st.markdown(":red[:material/error: Your answer could not be saved. Please try again.]", width="content")
        elif chosen is None:
            st.caption("Saves your question and the SQL for a manual review.", width="content")
        else:
            st.caption(f"Marked as {'correct' if chosen else 'incorrect'}. Saved for a manual review.", width="content")
