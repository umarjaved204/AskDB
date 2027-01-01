"""The check on another dataset: its answers are right, and its runner never touches another import.
The database tests use a schema of their own, so that a real import is not touched."""
import json
import logging

import pandas as pd
import pytest
from sqlalchemy import text

import run_eval
import run_import_check as check
from askdb import imports, llm, pipeline
from askdb.config import IMPORT_DB_NAME
from askdb.csv_files import read_files
from askdb.generate import SQLReply
from askdb.validation.backtranslate import Comparison, SQLQuestion
from test_imports import needs_import, read_connection, store  # noqa: F401  (store is a fixture)

CASES = check.read_questions()
ROWS = [case for case in CASES if case["expects"] == "rows"]


def read(name):
    """Without the code of AskDB, so that a mistake there does not change both answers. NO and NA are values."""
    return pd.read_csv(check.DATA / f"{name}.csv", keep_default_na=False, na_values=[""])


AIRPORTS, RUNWAYS, FREQUENCIES, REGIONS, COUNTRIES = map(
    read, ("airports", "runways", "airport-frequencies", "regions", "countries"))
LOCATED = AIRPORTS.merge(COUNTRIES, left_on="iso_country", right_on="code", suffixes=("", "_country"))
MEASURED = RUNWAYS.merge(LOCATED, left_on="airport_ref", right_on="id", suffixes=("", "_airport"))


def number(value):
    return pd.DataFrame([[value]])


def count_by_country(airports):
    return airports.groupby("name_country").size().reset_index()


def without_iata():
    served = set(AIRPORTS[AIRPORTS.iata_code.notna()].iso_region)
    return REGIONS[(REGIONS.iso_country == "SE") & ~REGIONS.code.isin(served)][["name"]]


def many_runways():
    counts = MEASURED[MEASURED.name_country == "Iceland"].groupby("airport_ref").size()
    return AIRPORTS[AIRPORTS.id.isin(counts[counts > 2].index)][["name"]]


PANDAS = {  # in the order of the questions
    "elevation": lambda: AIRPORTS[AIRPORTS.name == "Kiruna Airport"][["elevation_ft"]],
    "heliports": lambda: number(len(LOCATED[(LOCATED.name_country == "Norway") & (LOCATED.type == "heliport")])),
    "concrete": lambda: number(RUNWAYS.surface.str.lower().isin(["concrete", "con"]).sum()),
    "large": lambda: count_by_country(LOCATED[LOCATED.type == "large_airport"]),
    "scheduled": lambda: count_by_country(LOCATED[LOCATED.scheduled_service == "yes"]),
    "medium": lambda: LOCATED[(LOCATED.name_country == "Denmark") & (LOCATED.type == "medium_airport")
                              & (LOCATED.scheduled_service == "no")][["name"]],
    "frequencies": lambda: number(FREQUENCIES.airport_ref.isin(
        AIRPORTS[AIRPORTS.name == "Copenhagen Kastrup Airport"].id).sum()),
    "average": lambda: MEASURED.groupby("name_country").length_ft.mean().round(1).reset_index(),
    "longest": lambda: MEASURED.groupby("name_country").length_ft.max().reset_index(),
    "iceland": many_runways,
    "regions": without_iata,
}


def rows(data):
    return sorted(check.normalise(data).to_numpy().tolist(), key=str)


def test_the_questions_are_the_agreed_mix():
    assert [sum(case["expects"] == kind for case in CASES) for kind in ("rows", "clarification", "unanswerable")] == [
        11, 2, 2]
    assert len({case["question"] for case in CASES}) == 15
    assert sum("coded" in case for case in ROWS) >= 4
    assert [case["id"] for case in ROWS] == list(PANDAS)


@pytest.mark.parametrize("case", ROWS, ids=lambda case: case["id"])
def test_pandas_finds_the_expected_answer(case):
    assert case["rows"] and rows(PANDAS[case["id"]]()) == sorted(case["rows"], key=str)


@pytest.fixture
def stored(store):  # noqa: F811
    tables, _, _ = check.read_tables()
    return store(tables, imports.suggest_links(tables))


@needs_import
def test_sql_finds_the_expected_answers(stored, monkeypatch):
    monkeypatch.setattr(pipeline, "connect", read_connection)
    assert stored.unconfirmed == []
    for case in ROWS:  # one test, because the import is stored again for each
        data = pipeline.run_edited(case["question"], case["sql"], IMPORT_DB_NAME).data
        assert (list(data.columns), rows(data)) == (case["columns"], sorted(case["rows"], key=str)), case["question"]


def test_normalise():
    data = pd.DataFrame([[2, 2.50, " a ", ""], [-0.001, 1.005, "007", float("nan")], [True, 100, None, "x"]], dtype=object)
    assert check.normalise(data).to_numpy().tolist() == [
        ["2", "2.5", "a", None], ["0", "1.01", "007", None], ["true", "100", None, "x"]]


def test_the_saved_report_belongs_to_these_files_and_the_readme_has_its_numbers():
    report = json.loads(check.REPORT.read_text(encoding="utf-8"))
    assert report["questions_hash"] == check.hash_questions(CASES)
    assert report["files_fingerprint"] == check.read_tables()[2]
    assert [result["question"] for result in report["questions"]] == [case["question"] for case in CASES]
    readme = (run_eval.ROOT / "README.md").read_text(encoding="utf-8")
    table = readme.split("## A small check on other data")[1].split("## Repeat")[0]
    shown = [line.split("|")[2].strip() for line in table.splitlines() if line.startswith("|")][2:]
    for name, kind, number in zip(report["metrics"], ("rows", "clarification", "unanswerable"), shown, strict=True):
        right = [result["right"] for result in report["questions"] if result["expects"] == kind]
        assert report["metrics"][name] == {"count": sum(right), "total": len(right)}
        assert number == f"{sum(right)} of {len(right)}"


def test_no_links_are_found():
    assert imports.suggest_links(check.read_tables()[0]) == []


@pytest.fixture
def runner(store, monkeypatch, tmp_path):  # noqa: F811
    """The real runner and pipeline, with fake models that know every answer. Returns what it can be changed with."""
    by_question = {case["question"]: case for case in CASES}
    state = {"quota": 1000, "typed": "import"}

    def provider(name):
        def ask(system, question, reply_type):
            state["quota"] -= 1
            if state["quota"] < 0:
                error = RuntimeError("Limit reached: requests per day")
                error.status_code = 429
                raise error
            if reply_type is SQLQuestion:
                return SQLQuestion(question="The same?")
            if reply_type is Comparison:
                return Comparison(differences=[], verdict="same")
            case = by_question[question]
            return SQLReply(answerable=case["expects"] != "unanswerable", sql=case.get("sql", "SELECT NULL"),
                            interpretations=["a", "b"] if case["expects"] == "clarification" else [],
                            explanation="", confidence=1, tables=[], columns=[])
        ask.__name__ = name
        return ask

    for name in ("ask_groq", "ask_gemini"):
        monkeypatch.setattr(llm, name, provider(name))
        monkeypatch.setenv(f"{name[4:].upper()}_API_KEY", "fake")
    monkeypatch.setattr("builtins.input", lambda text: state["typed"])
    monkeypatch.setattr(pipeline, "connect", read_connection)
    monkeypatch.setattr(pipeline, "MULTI_QUERY", True)
    monkeypatch.setattr(run_eval, "exhausted", set())
    monkeypatch.setattr(run_eval, "outages", [])
    monkeypatch.setattr(run_eval, "TMP", tmp_path)
    monkeypatch.setattr(run_eval, "find_leaks", lambda: False)  # the passwords of the CI are ordinary words
    monkeypatch.setattr(check, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(check, "REPORT", tmp_path / "import_check.json")
    yield state
    logging.disable(logging.NOTSET)


@needs_import
def test_it_goes_on_after_a_quota_stop_and_deletes_its_import(runner, monkeypatch):
    runner["quota"] = 20
    with pytest.raises(SystemExit, match="Not finished"):
        check.main()
    first = imports.current()
    assert first and not check.REPORT.exists()

    runner["quota"] = 1000
    run_eval.exhausted.clear()
    monkeypatch.setattr("builtins.input", lambda text: pytest.fail("It asked to import again"))
    check.main()
    report = json.loads(check.REPORT.read_text(encoding="utf-8"))
    assert report["metrics"] == {"execution_match": {"count": 11, "total": 11},
                                 "ambiguous_handled": {"count": 2, "total": 2},
                                 "unanswerable_handled": {"count": 2, "total": 2}}
    assert report["questions_hash"] == check.hash_questions(CASES)
    assert imports.current() is None
    with pytest.raises(SystemExit, match="already ran"):
        check.main()


@needs_import
def test_another_import_is_never_touched(runner):
    mine = imports.store(read_files([("mine.csv", b"id\n1\n")]), [])
    with pytest.raises(SystemExit, match="Another import is stored"):
        check.main()
    for change in (lambda: imports.delete("check-"), lambda: imports.store(check.read_tables()[0], [], "check-")):
        with pytest.raises(imports.ImportFailed, match="Another import"):  # also when it appears at the last moment
            change()
    assert imports.current() == mine
    with read_connection() as conn:
        assert conn.execute(text("SELECT id FROM mine")).scalar_one() == 1


@needs_import
def test_nothing_is_stored_without_a_yes(runner):
    runner["typed"] = ""
    with pytest.raises(SystemExit, match="Nothing was stored"):
        check.main()
    assert imports.current() is None
