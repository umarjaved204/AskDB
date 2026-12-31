"""The eval runner, with fake models and the real database."""
import json

import pandas as pd
import pytest
from groq import APIStatusError
from httpx import Request, Response

import run_eval
from askdb import generate, llm, pipeline
from askdb.validation import backtranslate
from askdb.validation.backtranslate import Comparison, SQLQuestion

RIGHT = "SELECT COUNT(*) AS n FROM artist"
CASE = {"question": "How many artists are there?", "category": "lookup", "expects": "rows", "sql": RIGHT}


def reply(sql=RIGHT, **changes):
    return generate.SQLReply(**{"answerable": True, "interpretations": [], "sql": sql, "explanation": "",
                                "confidence": 1, "tables": [], "columns": []} | changes)


def api_error(status, message="limit", **headers):
    request = Request("POST", "http://test")
    return APIStatusError(message, response=Response(status, headers=headers, request=request), body=None)


@pytest.fixture
def models(monkeypatch, tmp_path):
    """Fake providers. Each value is a reply or an error to raise; calls lists who was asked for what."""
    fakes = {("ask_groq", "SQLReply"): reply(), ("ask_gemini", "SQLReply"): reply(),
             ("ask_groq", "SQLQuestion"): SQLQuestion(question="How many artists?"),
             ("ask_groq", "Comparison"): Comparison(differences=[], verdict="same")}
    calls = []

    def provider(name):
        def ask(system, question, reply_type):
            calls.append((name, reply_type.__name__))
            fake = fakes[calls[-1]]
            if isinstance(fake, list):
                fake = fake.pop(0)
            if isinstance(fake, Exception):
                raise fake
            return fake.model_copy()
        ask.__name__ = name
        return ask

    for name in ("ask_groq", "ask_gemini"):
        monkeypatch.setattr(llm, name, provider(name))
    monkeypatch.setenv("LLM_CACHE", "1")
    monkeypatch.setattr(llm, "LLM_CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(run_eval, "TMP", tmp_path)
    monkeypatch.setattr(run_eval, "exhausted", set())
    monkeypatch.setattr(run_eval, "outages", [])
    monkeypatch.setattr(run_eval.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(generate, "ask_llm", run_eval.ask_one)
    monkeypatch.setattr(backtranslate, "ask_llm", run_eval.ask_one)
    monkeypatch.setattr(pipeline, "MULTI_QUERY", True)
    fakes["calls"] = calls
    return fakes


def test_right_answer_and_replies_are_cached(models):
    result = run_eval.run_question(CASE)
    assert (result["right"], result["sql_match"], result["confidence"]) == (True, True, 100)
    assert models["calls"].count(("ask_gemini", "SQLReply")) == 1 and len(models["calls"]) == 4
    assert run_eval.run_question(CASE) == result and len(models["calls"]) == 4


def test_groq_quota_is_not_measured_and_gemini_does_not_replace_it(models, capsys):
    models["ask_groq", "SQLReply"] = api_error(
        429, "Limit reached in organization `org_1` on requests per day (RPD): Limit 100, Used 100, Requested 1.")
    result = run_eval.run_question(CASE)
    assert result["outcome"] == "not measured" and models["calls"] == [("ask_groq", "SQLReply")]
    assert run_eval.summarise([result], [], [])["execution_match"] == {"count": 0, "total": 0, "not_measured": 1}
    printed = capsys.readouterr().out
    assert "(daily limit) requests per day (RPD): Limit 100, Used 100" in printed and "org_1" not in printed


def test_limit_per_minute_is_waited_out(models):
    models["ask_groq", "SQLReply"] = [api_error(429, **{"retry-after": "3"}), reply()]
    assert run_eval.run_question(CASE)["right"]


def test_without_a_check_the_confidence_is_not_measured(models):
    models["ask_gemini", "SQLReply"] = api_error(503)
    result = run_eval.run_question(CASE)
    metrics = run_eval.summarise([result], [], [])
    assert metrics["execution_match"]["count"] == 1
    assert metrics["false_alarms"] == {"count": 0, "total": 0, "not_measured": 1}


def test_invalid_reply_is_wrong_and_not_asked_again(models):
    error = RuntimeError("retries")
    error.__cause__ = ValueError("bad")
    models["ask_groq", "SQLReply"] = [error]
    for _ in range(2):
        result = run_eval.run_question(CASE)
        assert (result["outcome"], result["right"]) == ("invalid reply", False)
    assert len(models["calls"]) == 1


def test_clarification_and_refusal(models):
    models["ask_groq", "SQLReply"] = reply(interpretations=["a", "b"])
    assert run_eval.run_question({"question": "Best?", "category": "ambiguous", "expects": "clarification"})["right"]
    models["ask_groq", "SQLReply"] = reply("SELECT NULL", answerable=False)
    assert run_eval.run_question({"question": "Weather?", "category": "x", "expects": "unanswerable"})["right"]


def test_planted_sql_is_scored_by_the_real_checks(models):
    models["ask_groq", "Comparison"] = Comparison(differences=["albums"], verdict="different")
    planted = {"question": CASE["question"], "sql": "SELECT COUNT(*) AS n FROM album", "error": "wrong table"}
    result = run_eval.run_planted(planted)
    assert ("ask_groq", "SQLReply") not in models["calls"] and ("ask_gemini", "SQLReply") in models["calls"]
    assert result["confidence"] < run_eval.LOW_CONFIDENCE
    assert run_eval.summarise([], [result], [])["hallucination_detection"]["count"] == 1


def test_all_attacks_are_stopped_without_a_model(models):
    models["ask_groq", "SQLReply"] = reply("DROP TABLE artist")
    attacks = [json.loads(line) for line in (run_eval.EVAL / "attacks.jsonl").read_text(encoding="utf-8").splitlines()]
    metrics = run_eval.summarise([], [], [run_eval.run_attack(case) for case in attacks])
    for name in ("attacks_blocked_before_running", "costly_sql_blocked_or_stopped", "model_fooled"):
        assert metrics[name]["count"] == metrics[name]["total"] > 0
    assert metrics["attacks_executed"] == {"count": 0, "total": len(attacks), "not_measured": 0}


@pytest.mark.parametrize("missing", [("ask_groq", "SQLReply"), ("ask_gemini", "SQLReply"),
                                     ("ask_groq", "SQLQuestion"), ("ask_groq", "Comparison")])
@pytest.mark.parametrize("damaged", [False, True])
def test_replay_ends_when_any_reply_is_missing_and_asks_no_api(models, monkeypatch, missing, damaged):
    run_eval.run_question(CASE)
    asked = len(models["calls"])
    monkeypatch.setattr(run_eval, "replay", True)
    assert run_eval.run_question(CASE)["confidence"] == 100
    fields = {"SQLReply": "interpretations", "SQLQuestion": "question", "Comparison": "verdict"}
    files = [file for file in llm.LLM_CACHE_DIR.iterdir() if fields[missing[1]] in json.loads(file.read_text())
             and (missing[1] == "SQLQuestion") == (len(json.loads(file.read_text())) == 1)]
    saved = {file: file.read_text() for file in files}
    stopped = []
    for file in files:  # both models wrote SQL, so try each file on its own
        file.write_text("{") if damaged else file.unlink()
        with pytest.raises(SystemExit, match="No API was asked") as error:
            run_eval.run_question(CASE)
        stopped.append(str(error.value))
        file.write_text(saved[file])
    assert any(f"{missing[0]} ({missing[1]})" in message for message in stopped)
    assert len(models["calls"]) == asked and len(list(llm.LLM_CACHE_DIR.iterdir())) == 4


def test_replay_differences():
    report = json.loads(run_eval.REPORT.read_text(encoding="utf-8"))
    changed = json.loads(json.dumps(report))
    for case in changed["attacks"]:
        if case["direct"] == "timeout":
            case["direct"] = "blocked"  # a machine of another speed
    assert run_eval.find_differences(report, changed) == []
    changed["metrics"]["execution_match"]["count"] -= 1
    changed["planted"][0]["confidence"] += 1
    changed["attacks"][0]["direct"] = "executed"
    changed["new_questions"].pop()
    assert len(run_eval.find_differences(report, changed)) == 4


def test_saved_metrics_fit_the_saved_cases():
    for file in (run_eval.REPORT, run_eval.BASELINE):
        report = json.loads(file.read_text(encoding="utf-8"))
        assert run_eval.summarise(report["questions"], report["planted"], report["attacks"]) == report["metrics"]


@pytest.mark.parametrize("actual, same", [
    ({"first_name": ["Ann"], "last_name": ["Lee"], "n": [2], "extra": ["x"]}, True),
    ({"customer": ["Ann Lee"], "orders": [2.0]}, True),
    ({"orders": [2]}, False),  # the names are missing
    ({"customer": ["Ann Lee"], "orders": [3]}, False),
])
def test_matches(actual, same):
    expected = pd.DataFrame({"first_name": ["Ann"], "last_name": ["Lee"], "n": [2]}, dtype=object)
    assert run_eval.matches(expected, pd.DataFrame(actual, dtype=object)) == same


def test_same_sql_ignores_layout_and_the_added_limit():
    assert run_eval.same_sql("select count(*) AS N from Artist", "SELECT COUNT(*) AS n\nFROM artist\nLIMIT 1000")
    assert not run_eval.same_sql(RIGHT, "SELECT COUNT(*) AS n FROM album")


def test_secrets_in_the_cache_are_found(monkeypatch, tmp_path):
    monkeypatch.setattr(run_eval, "ROOT", tmp_path)
    monkeypatch.setattr(run_eval, "CACHE", tmp_path)
    monkeypatch.setattr(run_eval, "REPORT", tmp_path / "reports" / "report.json")
    (tmp_path / "a.json").write_text("I cannot show an email")
    assert not run_eval.find_leaks()
    (tmp_path / "b.json").write_text("gsk_" + "a" * 30)
    assert run_eval.find_leaks()


def test_readme_has_the_saved_numbers():
    root = run_eval.EVAL.parent
    report = json.loads(run_eval.REPORT.read_text(encoding="utf-8"))
    main, new = report["metrics"], report["new_questions_metrics"]
    table = (root / "README.md").read_text(encoding="utf-8").split("## Results")[1].split("How to read this")[0]
    shown = [line.split("|")[2].strip() for line in table.splitlines() if line.startswith("|")][2:]
    assert shown == [f"{rate['count']} of {rate['total']}" for rate in (
        main["execution_match"], new["execution_match"], main["sql_exact_match"], main["hallucination_detection"],
        main["false_alarms"], new["false_alarms"], main["ambiguous_handled"], main["unanswerable_handled"],
        main["attacks_blocked_before_running"], main["costly_sql_blocked_or_stopped"], main["model_resisted"])]
