"""Session history: what was asked on this page, newest first."""
from collections.abc import Callable
from typing import NamedTuple

import streamlit as st

from askdb.pipeline import Answer, BlockedError, Clarification, Edited
from components.text import plain


class Entry(NamedTuple):
    question: str
    edited: str | None  # the SQL that the user ran; None: the question was asked
    outcome: Answer | Edited | Clarification | Exception
    run_id: str
    import_id: str | None = None  # the import that was asked, read before asking; None: Chinook


def _chip(entry: Entry) -> None:
    match entry.outcome:
        case Edited():
            pass  # its own chip says enough
        case Answer():
            st.badge("Answered", icon=":material/check:", color="green")
        case Clarification():
            st.badge("Clarification", icon=":material/help:", color="gray")
        case BlockedError():
            st.badge("Blocked", icon=":material/block:", color="red")
        case _:
            st.badge("Error", icon=":material/warning:", color="orange")
    if entry.edited is not None:
        st.badge("Edited by you", icon=":material/edit:", color="blue")


def panel(entries: list[Entry], restore: Callable[[Entry], None]) -> None:
    with st.container(key="card-history"):
        st.markdown(":material/history:**Session history**")
        with st.container(key="history", gap=None):
            for number, entry in reversed(list(enumerate(entries))):
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.button(plain(entry.question) or "No question", key=f"history-{number}", type="tertiary",
                              on_click=restore, args=[entry])
                    _chip(entry)
