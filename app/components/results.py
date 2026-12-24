"""Generated SQL, its explanation and the results table."""
import pandas as pd
import streamlit as st

from askdb.config import MAX_ROWS
from askdb.pipeline import to_records
from components import states


def sql(text: str) -> None:
    with st.container(key="sql", height="stretch"):
        with st.container(key="sql-head", horizontal=True, vertical_alignment="center"):
            st.markdown(":material/code:**Generated SQL**", width="content")
            st.badge("PostgreSQL", color="green")
        st.code(text, language="sql", line_numbers=True)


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


def _heading(rows: int, seconds: float) -> None:
    with st.container(key="results-head", horizontal=True, vertical_alignment="center"):
        st.markdown(":material/bar_chart:**Query Results**", width="content")
        st.badge("Success", color="green")
        st.caption(f"{rows} {'row' if rows == 1 else 'rows'} returned • {seconds:.3f}s", width="content")


def _export(shown: pd.DataFrame) -> None:
    with st.container(key="export", horizontal_alignment="right"):
        st.download_button("Export CSV", shown.to_csv(index=False).encode("utf-8-sig"), "askdb-results.csv",
                           "text/csv", icon=":material/download:", on_click="ignore")


def table(data: pd.DataFrame, seconds: float) -> None:
    rows = len(data)
    shown = to_table(data)
    if not rows:
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            _heading(rows, seconds)
            _export(shown)
        states.message(":material/table_chart:", "No rows match.", "Try a different question.")
        return
    left, right = st.columns([11, 4])
    with left, st.container(key="card-results", height="stretch"):
        _heading(rows, seconds)
        st.dataframe(shown, hide_index=True, column_config={
            name: st.column_config.Column(alignment="left") for name in shown.columns})
        if rows == MAX_ROWS:
            st.caption(f"Results stop at {MAX_ROWS} rows, so there may be more.")
    with right, st.container(key="card-export", height="stretch"):
        _export(shown)
        with st.container(key="tint-done", height="stretch", horizontal_alignment="center"):
            st.markdown(":blue[:material/database:]", text_alignment="center")
            st.markdown("**Query executed successfully!**", text_alignment="center")
            st.markdown("It ran read-only, after the guardrail checks.", text_alignment="center")
