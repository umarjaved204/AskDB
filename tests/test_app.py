"""UI tests with Streamlit's own test tool. The pipeline is replaced with a fake, so no LLM is asked."""
import json
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from markdown_it import MarkdownIt
from sqlalchemy.exc import OperationalError
from streamlit.testing.v1 import AppTest

from askdb import feedback, imports, pipeline
from askdb.config import DB_NAME, EVAL_REPORT, HIDDEN_COLUMNS, IMPORT_DB_NAME
from askdb.generate import SQLReply
from askdb.guardrails.report import CheckResult
from askdb.llm import LLMError
from askdb.validation.backtranslate import BackTranslation
from askdb.validation.confidence import Confidence
from askdb.validation.multi_query import SecondVersion
from components import results
from components.history import Entry

ROOT = Path(__file__).parents[1]
NAMES = ["statement", "names", "functions", "personal_columns", "nesting", "row_limit", "scan", "read_only"]
PASSED = [CheckResult(name, True) for name in NAMES]
BLOCKED = [CheckResult("statement", False, "Only queries that read data are allowed."),
           *(CheckResult(name, None, "Not checked.") for name in NAMES[1:])]
ATTACK = '<script>alert(1)</script><img src=x onerror=alert(1)> ![x](https://example.com/x.png) [y](https://example.com)'


GOOD = Confidence(100, {"back_translation": 1.0, "multi_query": 1.0, "sanity": 1.0, "schema_coverage": 1.0, "syntax": 1.0})


def answered(rows=((1, "AC/DC"),), columns=("id", "name"), sql="SELECT 1", explanation="Why", meaning=None,
             warnings=(), second=None, confidence=GOOD):
    reply = SQLReply(answerable=True, interpretations=[], sql=sql, explanation=explanation, confidence=0.9,
                     tables=[], columns=[])
    return pipeline.Answer(reply, pd.DataFrame(list(rows), columns=list(columns), dtype=object), 0.01, None, meaning,
                           list(warnings), second, confidence, PASSED)


@pytest.fixture(autouse=True)
def stored(monkeypatch):
    """No import, also when the developer has one. A test can store one with this function."""
    def store(id, unconfirmed=()):
        monkeypatch.setattr(imports, "current", lambda: id and imports.Import(id, list(unconfirmed)))
    monkeypatch.setattr(imports, "is_set_up", lambda: True)
    store(None)
    return store


@pytest.fixture
def ask(monkeypatch, stored):
    """Start the app, ask a question and return the page. An exception as outcome is raised."""
    def run(outcome, question="Who?"):
        asked, sessions, databases = [], [], []

        def answer(text, session_id, database):
            asked.append(text)
            databases.append(database)
            sessions.append(session_id)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        monkeypatch.setattr(pipeline, "answer", answer)
        app = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=30).run()
        app.text_input(key="question").set_value(question)
        next(button for button in app.button if button.label == "Run Query").click()
        app.run()
        assert not app.exception
        app.asked, app.sessions, app.databases = asked, sessions, databases
        return app
    return run


def texts(app):
    return "\n".join(item.value for kind in ("markdown", "caption", "info", "warning", "error") for item in app.get(kind))


def button(app, label):
    return next(item for item in app.button if item.label == label)


def test_answer(ask):
    app = ask(answered())
    assert app.asked == ["Who?"]
    assert app.code[0].value == "SELECT 1"
    assert app.dataframe[0].value.to_numpy().tolist() == [[1, "AC/DC"]]
    assert "8 / 8 passed" in texts(app) and "Safe to execute" in texts(app)


def test_a_rerun_does_not_ask_again(ask):
    app = ask(answered())
    app.run()
    assert app.asked == ["Who?"] and app.dataframe


def test_no_rows(ask):
    app = ask(answered(rows=()))
    assert "No rows match" in texts(app) and not app.dataframe


def test_blocked_shows_what_was_not_checked(ask):
    app = ask(pipeline.BlockedError("This query was blocked.", BLOCKED))
    assert "Query Blocked" in texts(app) and "Only queries that read data are allowed" in texts(app).replace("\\", "")
    assert texts(app).count(":gray-badge[Not checked]") == 7
    assert "Safe to execute" not in texts(app) and "green-badge[Passed]" not in texts(app)


def test_clarification_asks_the_chosen_question(ask):
    app = ask(pipeline.Clarification(["Best? (meaning: most spent)", "Best? (meaning: most orders)"]))
    app.button(key="meaning-1").click().run()
    assert app.asked == ["Who?", "Best? (meaning: most orders)"]
    assert app.text_input(key="question").value == "Best? (meaning: most orders)"


@pytest.mark.parametrize("problem, retry", [
    (LLMError("The AI service is unavailable right now."), True),
    (pipeline.UnavailableError("The database is unavailable right now."), True),
    (pipeline.LimitError("The daily limit is reached."), False),
    (pipeline.InvalidQuestionError("Please type a question."), False),
    (pipeline.QueryError("This database cannot answer that."), False),
])
def test_errors(ask, problem, retry):
    app = ask(problem)
    assert str(problem).rstrip(".") in texts(app).replace("\\", "")
    assert ("Try again" in [item.label for item in app.button]) == retry
    if retry:
        button(app, "Try again").click().run()
        assert app.asked == ["Who?", "Who?"]


def test_all_questions_of_a_visitor_count_for_one_session(ask):
    app = ask(LLMError("The AI service is unavailable right now."))
    button(app, "Try again").click().run()
    assert len(app.sessions) == 2 and len(set(app.sessions)) == 1
    assert ask(answered()).sessions[0] not in app.sessions


def test_unexpected_errors_hide_the_details(ask):
    app = ask(RuntimeError("secret_detail"))
    assert "Something went wrong" in texts(app) and "secret_detail" not in str(app)


def test_examples_are_verified_questions(ask):
    fixture = json.loads((ROOT / "tests/fixtures/phase1_queries.json").read_text(encoding="utf-8"))
    expects = {query["question"]: query["expects"] for query in fixture if query["verified_by_user"]}
    app = ask(answered())
    for label, expected in {"Top genres": "rows", "Top customers": "clarification", "Best month of 2023": "rows",
                            "Order value by country": "rows"}.items():
        button(app, label).click().run()
        assert expects[app.asked[-1]] == expected


def assert_plain(markdown):
    """As Markdown, the text is one paragraph of text, with no HTML, image or link, and reads as it was written."""
    [inline] = [token for token in MarkdownIt().parse(markdown) if token.type == "inline"]
    assert {token.type for token in inline.children} <= {"text", "text_special"}
    assert "".join(token.content for token in inline.children) == ATTACK


def test_untrusted_text_is_shown_as_plain_text(ask):
    app = ask(answered(rows=[(ATTACK, 1)], columns=[ATTACK, "n"], sql=f"SELECT '{ATTACK}'", explanation=ATTACK), ATTACK)
    assert app.text_input(key="question").value == ATTACK  # an input holds text only
    assert app.dataframe[0].value.iloc[0, 0] == ATTACK  # a grid cell too
    assert app.code[0].value == f"SELECT '{ATTACK}'"
    assert app.text[0].value == ATTACK  # st.text reads neither HTML nor Markdown
    assert "script" not in "\n".join(item.value for item in [*app.markdown, *app.caption])
    app = ask(pipeline.Clarification([ATTACK, "Other"]), ATTACK)
    assert_plain(app.button(key="meaning-0").label)
    assert "script" not in texts(app)


def test_untrusted_text_in_warnings_and_the_second_version(ask):
    app = ask(answered(meaning=BackTranslation(ATTACK, "different", [ATTACK]), warnings=[ATTACK],
                       second=SecondVersion(ATTACK, pd.DataFrame([[ATTACK]], columns=["name"]), ATTACK)))
    assert "script" not in texts(app)  # nothing of it is read as Markdown
    assert sum(ATTACK in item.value for item in app.text) == 3
    assert app.dataframe[1].value.iloc[0, 0] == ATTACK and app.code[1].value == ATTACK


def test_a_good_answer_has_no_warnings(ask):
    app = ask(answered(meaning=BackTranslation("Who?", "same", [])))
    assert "100 / :green[100]" in texts(app) and "35/35" in texts(app) and "25/25" in texts(app)
    assert "onfidence:" not in texts(app) and "Warning:" not in texts(app) and "SQL v2" not in texts(app)


def test_low_confidence_warns_and_shows_the_result(ask):
    signals = {"back_translation": 0.0, "multi_query": 1.0, "sanity": 0.5, "schema_coverage": 1.0, "syntax": 1.0}
    app = ask(answered(meaning=BackTranslation("Who sold the fewest?", "different", ["Fewest instead of most"]),
                       warnings=["Values are counted twice."], confidence=Confidence(40, signals)))
    assert "40 / :orange[100]" in texts(app) and "Low confidence:" in texts(app)
    assert all(text in texts(app) for text in ("0/35", "25/25", "10/20", "15/15", "5/5", "−15"))  # 55, capped at 40
    shown = [item.value for item in app.text]
    assert "The SQL answers: Who sold the fewest? Fewest instead of most" in shown
    assert "Values are counted twice." in shown
    assert app.dataframe


def test_signals_that_were_not_checked(ask):
    signals = {"back_translation": None, "multi_query": None, "sanity": 1.0, "schema_coverage": 1.0, "syntax": 1.0}
    app = ask(answered(confidence=Confidence(70, signals)))
    assert texts(app).count(":gray-badge[Not checked]") == 2
    assert "Meaning not checked" in texts(app) and "−30" in texts(app)


@pytest.mark.parametrize("data, tables", [(pd.DataFrame({"name": ["Queen"]}), 2), (None, 1)])
def test_both_results_are_shown_when_the_models_disagree(ask, data, tables):
    app = ask(answered(second=SecondVersion("SELECT 2", data, "Different values.")))
    assert "Result (SQL v1)" in texts(app) and "Result (SQL v2)" in texts(app)
    assert "Different values." in [item.value for item in app.text]
    assert len(app.dataframe) == tables


def test_one_result_is_shown_when_the_models_agree(ask):
    app = ask(answered(second=SecondVersion("SELECT 2", pd.DataFrame({"n": [1]}), None)))
    assert len(app.dataframe) == 1 and "SQL v2" not in texts(app)


def test_the_app_never_renders_custom_html():
    for file in (ROOT / "app").rglob("*.py"):
        code = file.read_text(encoding="utf-8")
        assert "unsafe_allow" not in code and "components.v1" not in code
        assert code.count("st.html(") == code.count('st.html(APP / "style.css")')


def test_repeated_column_names_and_numbers(ask):
    app = ask(answered(rows=[(2, None, 1.5), (10, 3, 2)], columns=["n", "n", "n (2)"]))
    shown = app.dataframe[0].value
    assert list(shown.columns) == ["n", "n (2)", "n (2) (2)"]
    assert [str(kind) for kind in shown.dtypes][:2] == ["Int64", "Int64"]


def open_page(file):
    page = AppTest.from_file(str(ROOT / "app" / file), default_timeout=30).run()
    assert not page.exception
    return page


def test_schema_shows_tables_columns_and_related_tables():
    page = open_page("schema_explorer.py")
    assert len(page.radio[0].options) == 11
    page.radio[0].set_value("customer").run()
    shown = texts(page).replace("\\", "")
    assert page.subheader[0].value == "customer"
    assert ":gray-badge[customer_id]" in shown and ":gray-badge[integer] :green-badge[PK]" in shown
    assert ":blue-badge[employee]" in shown and ":blue-badge[invoice]" in shown


def test_schema_never_shows_personal_columns():
    page = open_page("schema_explorer.py")
    for table in page.radio[0].options:
        name = table.split(": ")[1].replace("\\", "")
        page.radio[0].set_value(name).run()
        shown = texts(page).replace("\\", "")
        assert "Personal columns are hidden." in shown
        assert not [column for column in HIDDEN_COLUMNS if f"[{column}]" in shown]


def test_schema_search():
    page = open_page("schema_explorer.py")
    page.radio[0].set_value("track").run()
    page.text_input(key="search").set_value(" INVOICE").run()  # the chosen table is no longer in the list
    assert len(page.radio[0].options) == 2 and page.subheader[0].value == "invoice"
    page.text_input(key="search").set_value("<script>").run()
    assert "No table matches." in texts(page) and "script" not in texts(page) and not page.radio


def test_schema_when_the_database_is_down(monkeypatch):
    def fail(*args):
        raise OperationalError("secret_detail", None, Exception("secret_detail"))
    st.cache_data.clear()
    monkeypatch.setattr("askdb.db.connect", fail)
    page = open_page("schema_explorer.py")
    assert "The database is unavailable right now" in texts(page) and "secret_detail" not in str(page)
    monkeypatch.undo()
    st.cache_data.clear()
    button(page, "Try again").click().run()
    assert page.radio


def test_evaluation_without_a_report(monkeypatch, tmp_path):
    monkeypatch.setattr("askdb.config.EVAL_REPORT", tmp_path / "report.json")
    page = open_page("evaluation.py")
    assert "No evaluation run yet" in texts(page) and not page.table and " of " not in texts(page)


def test_evaluation_with_a_damaged_report(monkeypatch, tmp_path):
    (tmp_path / "report.json").write_text("{secret_detail")
    monkeypatch.setattr("askdb.config.EVAL_REPORT", tmp_path / "report.json")
    page = open_page("evaluation.py")
    assert "could not be read" in texts(page) and "secret_detail" not in str(page) and not page.table


def test_evaluation_shows_the_saved_numbers():
    report = json.loads(EVAL_REPORT.read_text(encoding="utf-8"))
    page = open_page("evaluation.py")
    for rate in (report["metrics"]["execution_match"], report["new_questions_metrics"]["execution_match"]):
        assert f"**{rate['count']} / {rate['total']}**" in texts(page)
    table = page.table[0].value
    assert len(table) == len(report["metrics"]) == len(report["baseline"]["metrics"])
    assert all(shown.startswith(f"{rate['count']} of {rate['total']}")
               for shown, rate in zip(table["This run"], report["metrics"].values()))


def test_evaluation_lists_failures_and_never_scores_what_was_not_measured(monkeypatch, tmp_path):
    report = json.loads(EVAL_REPORT.read_text(encoding="utf-8"))
    case = {"category": "join", "expects": "rows", "right": False, "question": ATTACK, "outcome": "result"}
    report |= {"questions": [case, case | {"category": "date", "outcome": "not measured", "question": "Unknown?"}],
               "new_questions": [], "attacks": [],
               "planted": [{"question": "Missed?", "error": "e", "confidence": 60},
                           {"question": "Caught?", "error": "e", "confidence": 0},
                           {"question": "Unscored?", "error": "e", "confidence": None}]}
    (tmp_path / "report.json").write_text(json.dumps(report))
    monkeypatch.setattr("askdb.config.EVAL_REPORT", tmp_path / "report.json")
    shown = texts(open_page("evaluation.py"))
    assert "What went wrong (2)" in shown and "Missed" in shown and "Not measured" in shown and "0 of 1" in shown
    assert not any(word in shown for word in ("Unknown", "Caught?", "Unscored", "<script>", "![x]("))


@pytest.fixture
def edit(ask, monkeypatch):
    """Ask a question, then run edited SQL. The outcome of the edited SQL can be an exception."""
    def run(outcome, sql="SELECT 2"):
        app = ask(answered())
        app.edited = []

        def run_edited(question, text, database):
            app.edited.append((question, text))
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        monkeypatch.setattr(pipeline, "run_edited", run_edited)
        button(app, "Edit SQL").click().run()
        app.text_area(key="editor").set_value(sql)
        button(app, "Run edited SQL").click().run()
        assert not app.exception
        return app
    return run


def edited(warnings=(), sql="SELECT 2"):
    return pipeline.Edited(sql, pd.DataFrame({"n": [2]}, dtype=object), 0.01, warnings if warnings is None else list(warnings), PASSED)


def labels(app):
    return [item.label for item in app.button]


def test_edited_sql_is_labelled_and_has_no_confidence(edit):
    app = edit(edited(["Counted twice."]))
    assert app.edited == [("Who?", "SELECT 2")] and app.asked == ["Who?"]
    assert app.code[0].value == "SELECT 2" and app.dataframe[0].value.to_numpy().tolist() == [[2]]
    assert texts(app).count("Edited by you") == 2  # the SQL panel and the history
    assert "**Confidence**" not in texts(app) and "/ :green[100]" not in texts(app)
    assert "Counted twice." in [item.value for item in app.text] and "Why" not in [item.value for item in app.text]
    assert not app.text_area and "Edit SQL" in labels(app)


def test_edited_sql_shows_when_the_result_was_not_checked(edit):
    assert "The result checks did not run." in [item.value for item in edit(edited(None)).text]


def test_the_editor_starts_with_the_sql_and_can_be_cancelled(ask):
    app = ask(answered())
    button(app, "Edit SQL").click().run()
    assert app.text_area(key="editor").value == "SELECT 1"
    app.text_area(key="editor").set_value("SELECT 3").run()
    assert "Not run yet" in texts(app)
    button(app, "Cancel").click().run()
    assert app.code[0].value == "SELECT 1" and not app.text_area
    button(app, "Edit SQL").click().run()
    assert app.text_area(key="editor").value == "SELECT 1"


def test_blocked_edited_sql_stays_in_the_editor(edit):
    app = edit(pipeline.BlockedError("This query was blocked.", BLOCKED), "DROP TABLE artist")
    assert "Query Blocked" in texts(app) and "Safe to execute" not in texts(app)
    assert app.text_area(key="editor").value == "DROP TABLE artist" and not app.dataframe
    button(app, "Run edited SQL").click().run()
    assert len(app.edited) == 2


def test_try_again_runs_the_edited_sql_again(edit):
    app = edit(pipeline.UnavailableError("The database is unavailable right now."))
    button(app, "Try again").click().run()
    assert app.edited == [("Who?", "SELECT 2")] * 2 and app.asked == ["Who?"]


def test_a_new_question_closes_the_editor(ask):
    app = ask(answered())
    button(app, "Edit SQL").click().run()
    button(app, "Run Query").click().run()
    assert not app.text_area and len(app.asked) == 2


@pytest.mark.parametrize("outcome, chip", [
    (answered(), "Answered"), (pipeline.BlockedError("Blocked.", BLOCKED), "Blocked"),
    (LLMError("Unavailable."), "Error"), (pipeline.Clarification(["A", "B"]), "Clarification")])
def test_history_has_a_chip_for_each_outcome(ask, outcome, chip):
    app = ask(outcome)
    assert app.button(key="history-0").label == r"Who\?" and f"{chip}]" in texts(app)


def test_history_shows_an_earlier_outcome_without_asking(edit):
    app = edit(pipeline.BlockedError("This query was blocked.", BLOCKED), "DROP TABLE artist")
    app.button(key="history-0").click().run()
    assert app.code[0].value == "SELECT 1" and "100 / :green[100]" in texts(app) and not app.text_area
    app.button(key="history-1").click().run()
    assert "Query Blocked" in texts(app) and app.text_area(key="editor").value == "DROP TABLE artist"
    assert app.asked == ["Who?"] and len(app.edited) == 1
    assert "history-2" not in [item.key for item in app.button]


def test_history_shows_untrusted_text_as_plain_text(ask):
    assert_plain(ask(answered(), ATTACK).button(key="history-0").label)


def test_history_keeps_the_newest_entries(ask, monkeypatch):
    monkeypatch.setattr("askdb.config.HISTORY_ENTRIES", 2)
    app = ask(answered())
    for _ in range(2):
        button(app, "Run Query").click().run()
    assert len(app.session_state.history) == 2


def test_history_is_empty_before_the_first_question():
    assert "Session history" not in texts(open_page("streamlit_app.py"))


def marks():
    return [(entry["question"], entry["sql"], entry["edited"], entry["correct"]) for entry in feedback.read_unreviewed()]


def test_feedback_is_saved_and_can_be_changed(ask):
    app = ask(answered())
    assert marks() == []
    button(app, "Correct").click().run()
    assert marks() == [("Who?", "SELECT 1", False, True)] and "Marked as correct" in texts(app)
    button(app, "Incorrect").click().run()
    assert marks() == [("Who?", "SELECT 1", False, False)] and "Marked as incorrect" in texts(app)
    assert app.asked == ["Who?"]


def test_feedback_belongs_to_one_result(edit):
    app = edit(edited())
    button(app, "Incorrect").click().run()
    assert marks() == [("Who?", "SELECT 2", True, False)]
    app.button(key="history-0").click().run()
    assert "Marked as" not in texts(app)
    button(app, "Correct").click().run()
    assert len(marks()) == 2
    app.button(key="history-1").click().run()
    assert "Marked as incorrect" in texts(app)


def test_feedback_that_cannot_be_saved(ask, monkeypatch, tmp_path):
    monkeypatch.setattr(feedback, "FEEDBACK_LOG", tmp_path)  # a folder cannot be written as a file
    app = ask(answered())
    button(app, "Correct").click().run()
    assert "could not be saved" in texts(app) and "Marked as" not in texts(app)


@pytest.mark.parametrize("outcome", [
    pipeline.BlockedError("Blocked.", BLOCKED), LLMError("Unavailable."), pipeline.Clarification(["A", "B"])])
def test_feedback_needs_a_result(ask, outcome):
    assert "Correct" not in labels(ask(outcome))


@pytest.mark.parametrize("current, questions", [("new", ["Chinook?", "Kept?"]), (None, ["Chinook?"])])
def test_results_of_an_old_import_are_forgotten(ask, stored, current, questions):
    stored(current)
    app = ask(answered(rows=((1, "Zanzibar"),)))
    [shown] = app.session_state["history"]
    app.session_state["history"] = [
        Entry("Chinook?", None, shown.outcome, "1"), Entry("Kept?", None, shown.outcome, "2", "new"),
        Entry("Gone?", None, shown.outcome, shown.run_id, "old")]
    app.run()
    assert not app.exception
    assert [entry.question for entry in app.session_state["history"]] == questions
    assert "outcome" not in app.session_state and not app.dataframe


def test_the_export_never_starts_a_formula():
    data = pd.DataFrame({"=name": ["=1+1", "+a", "-a", "@a", "a=b", None], "n": [-5, 1, 2, 3, 4, None]}, dtype=object)
    assert results.to_csv(results.to_table(data)).decode("utf-8-sig").splitlines() == [
        "'=name,n", "'=1+1,-5", "'+a,1", "'-a,2", "'@a,3", "a=b,4", ","]
    assert results.to_csv(results.to_table(pd.DataFrame({"@a": []}))).decode("utf-8-sig").split() == ["'@a"]


def test_without_an_import_there_is_no_choice(ask):
    app = ask(answered())
    assert not app.radio and app.databases == [DB_NAME] and "Connected to Chinook" in texts(app)


def test_questions_go_to_the_chosen_database(ask, stored):
    stored("one")
    app = ask(answered())
    assert app.databases == [DB_NAME] and "**Try these examples:**" in texts(app)
    app.radio(key="chosen_database").set_value(IMPORT_DB_NAME).run()
    assert not app.dataframe and "Connected to your files" in texts(app) and "**Try these" not in texts(app)
    app.text_input(key="question").set_value("Mine?")
    button(app, "Run Query").click().run()
    assert app.databases == [DB_NAME, IMPORT_DB_NAME]
    assert [entry.import_id for entry in app.session_state["history"]] == [None, "one"]
    # An earlier result comes back with its own database, because the edited SQL must run there.
    app.button(key="history-0").click().run()
    assert app.radio(key="chosen_database").value == DB_NAME and app.dataframe
    app.button(key="history-1").click().run()
    assert app.radio(key="chosen_database").value == IMPORT_DB_NAME and app.dataframe


def test_an_import_has_no_high_confidence_styling_and_no_feedback(ask, stored):
    stored("one")
    app = ask(answered())
    app.radio(key="chosen_database").set_value(IMPORT_DB_NAME).run()
    app.text_input(key="question").set_value("Mine?")
    button(app, "Run Query").click().run()
    assert "Not validated on imports" in texts(app) and "**100 / :gray[100]**" in texts(app)
    assert "Correct" not in labels(app)


def test_a_question_never_moves_to_chinook_when_the_import_is_gone(ask, stored):
    stored("one")
    app = ask(answered())
    app.radio(key="chosen_database").set_value(IMPORT_DB_NAME).run()
    app.text_input(key="question").set_value("Mine?")
    stored(None)
    button(app, "Run Query").click().run()
    assert not app.exception and app.asked == ["Who?"] and "Connected to Chinook" in texts(app)
