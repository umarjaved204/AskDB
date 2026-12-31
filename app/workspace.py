"""Query Workspace: ask a question and see the SQL, the guardrail checks and the result."""
import logging
from uuid import uuid4

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from askdb import feedback, pipeline
from askdb.config import DB_NAME, HISTORY_ENTRIES, IMPORT_DB_NAME, MAX_QUESTION_LENGTH
from askdb.guardrails.report import CheckResult
from askdb.llm import LLMError
from components import checklist, database, history, results, states, trust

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
    st.session_state.edited = None
    st.session_state.pop("outcome", None)
    close_editor()


def open_editor(sql: str) -> None:
    st.session_state.editing = st.session_state.editor = sql


def close_editor() -> None:
    st.session_state.pop("editing", None)


def run_edited() -> None:
    """Button callback, like ask. The editor stays open until the SQL has run."""
    st.session_state.edited = st.session_state.editing = st.session_state.editor
    st.session_state.pop("outcome", None)


def restore(entry: history.Entry) -> None:
    """Show an earlier outcome again, with the database it belongs to. Nothing is asked or run."""
    st.session_state.chosen_database = IMPORT_DB_NAME if entry.import_id else DB_NAME
    st.session_state.question = st.session_state.asked = entry.question
    st.session_state.edited, st.session_state.outcome = entry.edited, entry.outcome
    st.session_state.run_id = entry.run_id
    if entry.edited is not None and isinstance(entry.outcome, Exception):
        open_editor(entry.edited)
    else:
        close_editor()


def forget_old_imports() -> None:
    """Drop the results of an import that was deleted or replaced, perhaps in another tab."""
    entries = st.session_state.get("history", [])
    # Without a connection the id is None: rather forget too much than show deleted data.
    kept = [entry for entry in entries if entry.import_id in (None, st.session_state.get("import_id"))]
    if len(kept) == len(entries):
        return
    st.session_state.history = kept
    # Without an outcome, a new question is waiting for its answer.
    if "outcome" in st.session_state and st.session_state.run_id not in [entry.run_id for entry in kept]:
        database.clear_result()


def mark(correct: bool) -> None:
    """Button callback: save whether the result on the page is correct."""
    run_id, outcome = st.session_state.run_id, st.session_state.outcome
    marks = st.session_state.setdefault("marks", {})
    if marks.get(run_id) is correct:
        return
    edited = isinstance(outcome, pipeline.Edited)
    try:
        feedback.save(run_id, question=st.session_state.asked, sql=outcome.sql if edited else outcome.reply.sql,
                      edited=edited, correct=correct)
    except OSError:
        log.exception("Feedback could not be saved")
        st.session_state.mark_failed = True
    else:
        marks[run_id] = correct


def ask_feedback(subject: str = "this result") -> None:
    """Not for an import: the marks are for the examples and the eval, which are only about Chinook."""
    if not is_chinook:
        return
    chosen = st.session_state.get("marks", {}).get(st.session_state.run_id)
    results.feedback(subject, chosen, st.session_state.pop("mark_failed", False), mark)


def get_outcome(question: str, edited: str | None) -> pipeline.Answer | pipeline.Edited | pipeline.Clarification | Exception:
    try:
        if edited is not None:
            return pipeline.run_edited(question, edited, database.chosen())
        return pipeline.answer(question, st.session_state.setdefault("session_id", str(uuid4())), database.chosen())
    except (pipeline.QueryError, LLMError) as error:
        return error  # its message is safe to show
    except SQLAlchemyError:
        log.exception("Database request failed")
        return states.DATABASE_DOWN
    except Exception:
        log.exception("Unexpected error")
        return RuntimeError("Something went wrong. Please try again.")


def show_sql(sql: str, edited: bool, checks: list[CheckResult]) -> None:
    left, right = st.columns([8, 7])
    with left:
        if "editing" in st.session_state:
            results.editor(run_edited, close_editor)
        else:
            results.sql(sql, edited, open_editor)
    with right:
        checklist.guardrails(checks)


def show(outcome: pipeline.Answer | pipeline.Edited | pipeline.Clarification | Exception) -> None:
    edited = st.session_state.edited is not None
    if edited and isinstance(outcome, Exception):
        results.editor(run_edited, None)
    match outcome:
        case pipeline.Clarification():
            states.clarification(outcome.interpretations, ask)
        case pipeline.BlockedError():
            states.blocked(outcome.guardrails)
        case Exception():
            states.error(outcome, run_edited if edited else lambda: ask(st.session_state.asked))
        case pipeline.Edited():
            show_sql(outcome.sql, True, outcome.guardrails)
            results.explanation("You edited this SQL, so it has no explanation and no confidence score.")
            trust.warnings(outcome)
            results.table(outcome.data, outcome.seconds)
            ask_feedback()
        case _:
            main, side = st.columns([19, 6])
            with main:
                show_sql(outcome.reply.sql, False, outcome.guardrails)
                results.explanation(outcome.reply.explanation)
                trust.warnings(outcome)
            with side:
                trust.confidence(outcome.confidence, validated=is_chinook)
            if outcome.second and outcome.second.difference:
                results.two_tables(outcome.data, outcome.seconds, outcome.second)
                ask_feedback("the first result (SQL v1)")
            else:
                results.table(outcome.data, outcome.seconds)
                ask_feedback()


is_chinook = database.chosen() == DB_NAME
forget_old_imports()
states.header("Query Workspace", "Ask questions about your database using natural language.")
# Streamlit forgets what is in an input when another page is opened.
st.session_state.setdefault("question", st.session_state.get("asked", ""))

with st.form("ask", enter_to_submit=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.text_input(
            "Your question", key="question", max_chars=MAX_QUESTION_LENGTH, label_visibility="collapsed",
            placeholder="Which 3 genres brought in the most revenue?" if is_chinook else "Ask about your files", icon=":material/chat:")
        st.form_submit_button(
            "Run Query", type="primary", icon=":material/play_arrow:", on_click=ask,
            shortcut=None if "editing" in st.session_state else "Ctrl+Enter")  # then it runs the edited SQL

if is_chinook:
    with st.container(horizontal=True, vertical_alignment="center", key="examples"):
        st.markdown("**Try these examples:**", width="content")
        for label, icon, example in EXAMPLES:
            st.button(label, icon=icon, on_click=ask, args=[example])

body = st.container(key="body").empty()
if "asked" in st.session_state and "outcome" not in st.session_state:
    question, edited = st.session_state.asked, st.session_state.edited
    with body.container(), states.loading(
            "Writing the SQL, checking that it is safe, running it, then checking the answer." if edited is None
            else "Checking that your SQL is safe, running it, then checking the result."):
        outcome = st.session_state.outcome = get_outcome(question, edited)
    entries = st.session_state.setdefault("history", [])
    st.session_state.run_id = uuid4().hex
    entries.append(history.Entry(question, edited, outcome, st.session_state.run_id, database.import_id()))
    del entries[:-HISTORY_ENTRIES]
    if edited is not None and not isinstance(outcome, Exception):
        close_editor()
        st.rerun()  # the question bar above gets its shortcut back
with body.container():
    if "outcome" in st.session_state:
        show(st.session_state.outcome)
    else:
        states.message(":gray[:material/database:]", "No question yet", "Type a question, or pick an example." if is_chinook else "Type a question about your files.")
if "history" in st.session_state:
    history.panel(st.session_state.history, restore)
