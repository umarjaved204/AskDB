"""Query Workspace: ask a question and see the SQL, the guardrail checks and the result."""
import logging

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from askdb import pipeline
from askdb.config import MAX_QUESTION_LENGTH
from askdb.llm import LLMError
from components import checklist, results, states, trust

log = logging.getLogger(__name__)

# Label, icon and question. Each question is in tests/fixtures/phase1_queries.json.
EXAMPLES = [
    ("Top genres", ":material/star:", "Which 3 genres brought in the most revenue?"),
    ("Top customers", ":material/group:", "Show me the top customers"),
    ("Best month of 2023", ":material/monitoring:", "Which month in 2023 had the highest revenue?"),
    ("Order value by country", ":material/public:", "What is the average order value per country?"),
]


def ask(question: str | None = None) -> None:
    """Button callback: the question is answered in the run that follows. None takes the typed question."""
    if question is not None:
        st.session_state.question = question
    st.session_state.asked = st.session_state.question
    st.session_state.pop("outcome", None)


def get_outcome(question: str) -> pipeline.Answer | pipeline.Clarification | Exception:
    try:
        return pipeline.answer(question)
    except (pipeline.QueryError, LLMError) as error:
        return error  # its message is safe to show
    except SQLAlchemyError:
        log.exception("Database request failed")
        return pipeline.UnavailableError("The database is unavailable right now. Please try again in a minute.")
    except Exception:
        log.exception("Unexpected error")
        return RuntimeError("Something went wrong. Please try again.")


def show(outcome: pipeline.Answer | pipeline.Clarification | Exception) -> None:
    match outcome:
        case pipeline.Clarification():
            states.clarification(outcome.interpretations, ask)
        case pipeline.BlockedError():
            states.blocked(outcome.guardrails)
        case Exception():
            states.error(outcome, ask)
        case _:
            main, side = st.columns([19, 6])
            with main:
                left, right = st.columns([8, 7])
                with left:
                    results.sql(outcome.reply.sql)
                with right:
                    checklist.guardrails(outcome.guardrails)
                results.explanation(outcome.reply.explanation)
                trust.warnings(outcome)
            with side:
                trust.confidence(outcome.confidence)
            if outcome.second and outcome.second.difference:
                results.two_tables(outcome.data, outcome.seconds, outcome.second)
            else:
                results.table(outcome.data, outcome.seconds)


with st.container(key="head"):
    with st.container(key="status", horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.title("Query Workspace", anchor=False, width="content")
        st.markdown(":green[●] Connected to Chinook" if states.database_ready() else ":red[■] Database offline",
                    width="content")
    st.markdown("Ask questions about your database using natural language.")

with st.form("ask", enter_to_submit=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.text_input(
            "Your question", key="question", max_chars=MAX_QUESTION_LENGTH, label_visibility="collapsed",
            placeholder="Which 3 genres brought in the most revenue?", icon=":material/chat:")
        st.form_submit_button(
            "Run Query", type="primary", icon=":material/play_arrow:", shortcut="Ctrl+Enter", on_click=ask)

with st.container(horizontal=True, vertical_alignment="center", key="examples"):
    st.markdown("**Try these examples:**", width="content")
    for label, icon, example in EXAMPLES:
        st.button(label, icon=icon, on_click=ask, args=[example])

body = st.container(key="body").empty()
if "asked" in st.session_state and "outcome" not in st.session_state:
    with body.container(), states.loading():
        st.session_state.outcome = get_outcome(st.session_state.asked)
with body.container():
    if "outcome" in st.session_state:
        show(st.session_state.outcome)
    else:
        states.message(":material/database:", "No question yet", "Type a question, or pick an example.")
