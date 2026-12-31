"""Confidence card and the warnings about an answer."""
import streamlit as st

from askdb.pipeline import Answer, Edited
from askdb.validation.confidence import Confidence, breakdown

LABELS = {
    "back_translation": "Same meaning",
    "multi_query": "Second SQL version",
    "sanity": "Result checks",
    "schema_coverage": "Schema coverage",
    "syntax": "Syntax",
}


def confidence(value: Confidence, validated: bool = True) -> None:
    """Validated: the eval measured the score on this database. Otherwise a high score gets no green."""
    parts, cap = breakdown(value)
    with st.container(key="card-confidence", height="stretch"):
        st.markdown("**Confidence**")
        with st.container(key="score", horizontal=True, vertical_alignment="center"):
            color = "orange" if value.low else "green" if validated else "gray"
            st.markdown(f"**{value.score} / :{color}[100]**", width="content")
            if value.low:
                st.badge("Low", icon=":material/warning:", color="orange")
        if not validated:
            st.markdown(":gray-badge[:material/info: Not validated on imports]")
        with st.container(key="parts", gap=None):
            for part in parts:
                with st.container(horizontal=True, vertical_alignment="center", wrap=False):
                    st.markdown(LABELS[part.name])
                    if part.points is None:
                        st.markdown(":gray-badge[Not checked]", width="content")
                    else:
                        st.progress(part.points / part.maximum, width=46)
                        st.markdown(f"{part.points}/{part.maximum}", width="content")
            if cap:
                with st.container(horizontal=True, vertical_alignment="center", wrap=False):
                    st.markdown("Meaning not checked" if value.signals["back_translation"] is None
                                else "Different meaning")
                    st.markdown(f"−{cap}", width="content")
        if any(part.points is None for part in parts):
            st.caption("The other checks count for more when one did not run.")


def _warning(number: int, label: str, text: str) -> None:
    with st.container(key=f"warning-{number}", horizontal=True, wrap=False):
        st.markdown(f":material/warning: **{label}:**", width="content")
        st.text(text)  # it can hold names from the SQL or words from the LLM, so never Markdown


def warnings(answer: Answer | Edited) -> None:
    found = []
    if isinstance(answer, Answer):
        if answer.confidence.low:
            found.append(("Low confidence", "This result may not answer your question."))
        check = answer.back_translation
        if check and check.verdict != "same":
            label = "Different meaning" if check.verdict == "different" else "Partly different meaning"
            found.append((label, " ".join([f"The SQL answers: {check.question}", *check.differences])))
    elif answer.warnings is None:  # an answer shows this in its confidence card
        found.append(("Not checked", "The result checks did not run."))
    found += [("Warning", text) for text in answer.warnings or []]
    for number, (label, text) in enumerate(found):
        _warning(number, label, text)
