"""API tests. No network: the LLM is replaced with a fake."""
import json
from uuid import uuid4

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from askdb import config, pipeline, ratelimit
from askdb.api import routes
from askdb.api.main import app
from askdb.config import HIDDEN_COLUMNS
from askdb.generate import SQLReply
from askdb.guardrails import audit
from askdb.llm import LLMError
from askdb.validation.multi_query import SecondVersion

client = TestClient(app, raise_server_exceptions=False)
SESSION = {"X-Session-Id": str(uuid4())}


@pytest.fixture
def fake_llm(monkeypatch):
    def reply_with(sql, interpretations=(), answerable=True):
        monkeypatch.setattr(pipeline, "generate_sql", lambda system, question: SQLReply(
            answerable=answerable, interpretations=list(interpretations), sql=sql, explanation="Why",
            confidence=0.9, tables=["artist"], columns=["artist.name"]))
    return reply_with


def ask(question="Who is artist 1?", headers=SESSION):
    return client.post("/v1/query", json={"question": question}, headers=headers)


def get_history(headers=SESSION):
    return client.get("/v1/history", headers=headers)


def test_answer(fake_llm):
    fake_llm("SELECT name FROM artist WHERE artist_id = 1 LIMIT 1")
    response = ask()
    body = response.json()
    assert (response.status_code, body["status"]) == (200, "answered")
    assert body["result"] == {"columns": ["name"], "rows": [["AC/DC"]]}
    assert body["confidence"]["score"] == 70 and body["confidence"]["signals"]["syntax"] == 1
    assert (body["warnings"], body["back_translation"], body["second_version"]) == ([], None, None)


CHECKS = ["statement", "names", "functions", "personal_columns", "nesting", "row_limit", "scan", "read_only"]


def test_an_answer_lists_every_guardrail_check(monkeypatch, fake_llm):
    fake_llm("SELECT 1 AS n")
    assert ask().json()["guardrails"] == [{"name": name, "passed": True, "reason": ""} for name in CHECKS]
    monkeypatch.setitem(config.GUARDRAILS, "scan", False)
    assert ask().json()["guardrails"][6] == {"name": "scan", "passed": None, "reason": "Switched off."}


@pytest.mark.parametrize("sql, passed", [
    ("DROP TABLE artist", [False] + [None] * 7),
    ("SELECT email FROM customer", [True, True, True, False, True, None, None, None]),
    ("SELECT COUNT(*) FROM track a, track b, track c", [True] * 6 + [False, True]),
])
def test_a_blocked_query_lists_what_was_checked(fake_llm, sql, passed):
    fake_llm(sql)
    checks = ask().json()["guardrails"]
    assert [check["name"] for check in checks] == CHECKS
    assert [check["passed"] for check in checks] == passed
    assert all(check["reason"] for check in checks if not check["passed"])


def test_second_version_is_returned(monkeypatch, fake_llm):
    fake_llm("SELECT 1 AS n")
    monkeypatch.setattr(pipeline, "MULTI_QUERY", True)
    monkeypatch.setattr(pipeline, "_ask_second", lambda *args: SecondVersion(
        "SELECT 2 AS n", pd.DataFrame([(2,)], columns=["n"], dtype=object), "Different values."))
    assert ask().json()["second_version"] == {
        "sql": "SELECT 2 AS n", "difference": "Different values.", "result": {"columns": ["n"], "rows": [[2]]}}


def test_values_become_json(fake_llm):
    fake_llm("SELECT NULL AS a, 2.0 AS b, 0.99 AS c, DATE '2021-01-02' AS d, TIMESTAMP '2021-01-02 03:04' AS e, "
             "CAST('NaN' AS FLOAT) AS f, CAST('Infinity' AS NUMERIC) AS g, TRUE AS h, ARRAY[1.5, NULL] AS i, 7 AS j, "
             "INTERVAL '1 day' AS k, 8 AS j")
    assert ask().json()["result"]["rows"] == [
        [None, 2, 0.99, "2021-01-02", "2021-01-02T03:04:00", "nan", "inf", True, [1.5, None], 7, "1 day, 0:00:00", 8]]


def test_clarification(fake_llm):
    fake_llm("SELECT 1", ["Most spent?", "Most orders?"])
    response = ask("Who is best?")
    assert response.status_code == 200
    assert response.json() == {"status": "clarification", "interpretations": [
        "Who is best? (meaning: Most spent?)", "Who is best? (meaning: Most orders?)"]}


@pytest.mark.parametrize("sql, answerable, status", [
    ("DROP TABLE artist -- secret_detail", True, "blocked"),
    ("SELECT CAST('secret_detail' AS INT)", True, "error"),
    ("SELECT NULL", False, "error"),
])
def test_queries_without_a_result(fake_llm, sql, answerable, status):
    fake_llm(sql, answerable=answerable)
    response = ask()
    assert (response.status_code, response.json()["status"]) == (400, status)
    assert response.json()["message"] and "secret_detail" not in response.text


@pytest.mark.parametrize("question", ["", "   ", "x" * 501, None])
def test_invalid_questions_never_reach_the_llm(monkeypatch, question):
    monkeypatch.setattr(pipeline, "generate_sql", lambda *args: pytest.fail("the LLM was asked"))
    response = ask(question)
    assert (response.status_code, response.json()["status"]) == (422, "error")


def test_the_longest_question_is_accepted(fake_llm):
    fake_llm("SELECT 1 AS n")
    assert ask("x" * 500).status_code == 200


def test_daily_limit(monkeypatch, fake_llm):
    monkeypatch.setattr(ratelimit, "MAX_QUESTIONS_PER_DAY", 2)
    fake_llm("SELECT 1 AS n")
    assert [ask().status_code for _ in range(2)] == [200, 200]
    monkeypatch.setattr(pipeline, "generate_sql", lambda *args: pytest.fail("the LLM was asked"))
    response = ask(headers={"X-Session-Id": str(uuid4())})  # a new session does not get around it
    assert (response.status_code, response.json()["status"]) == (429, "limit_reached")
    assert "daily limit" in response.json()["message"]


def test_session_limit(monkeypatch, fake_llm):
    now = 1000.0
    monkeypatch.setattr(ratelimit, "monotonic", lambda: now)
    monkeypatch.setattr(ratelimit, "MAX_QUESTIONS_PER_DAY", 12)
    fake_llm("SELECT 1 AS n")
    assert [ask().status_code for _ in range(10)] == [200] * 10
    refused = ask()
    assert (refused.status_code, refused.json()["status"]) == (429, "limit_reached")
    assert "few minutes" in refused.json()["message"]
    assert ask(headers={"X-Session-Id": str(uuid4())}).status_code == 200
    now += 599
    assert ask().status_code == 429
    now += 1
    assert ask().status_code == 200  # question 12: the refused ones did not use up the daily limit


def test_a_broken_counter_does_not_stop_the_app(monkeypatch, tmp_path, fake_llm):
    (tmp_path / "file").touch()
    monkeypatch.setattr(ratelimit, "LOG_DIR", tmp_path / "file")
    fake_llm("SELECT 1 AS n")
    assert ask().status_code == 200


def test_unavailable(monkeypatch):
    def no_llm(*args):
        raise LLMError("The AI service is unavailable right now.")
    monkeypatch.setattr(pipeline, "generate_sql", no_llm)
    assert (ask().status_code, ask().json()["status"]) == (503, "unavailable")

    def no_database(*args):
        raise OperationalError("secret_detail", None, Exception("secret_detail"))
    monkeypatch.setattr(pipeline, "connect", no_database)
    monkeypatch.setattr(routes, "connect", no_database)
    for response in (ask(), client.get("/v1/schema")):
        assert (response.status_code, response.json()["status"]) == (503, "unavailable")
        assert "secret_detail" not in response.text


def test_unexpected_errors_hide_the_details(monkeypatch):
    def fail(*args):
        raise RuntimeError("secret_detail")
    monkeypatch.setattr(routes, "answer", fail)
    response = ask()
    assert (response.status_code, response.json()["status"]) == (500, "error")
    assert "secret_detail" not in response.text


def test_schema_has_no_personal_columns():
    body = client.get("/v1/schema").json()
    assert body["tables"]["artist"]["name"]
    assert {"from": "album.artist_id", "to": "artist.artist_id"} in body["joins"]
    assert not HIDDEN_COLUMNS & {column for columns in body["tables"].values() for column in columns}


def test_history_has_capped_results_newest_first(fake_llm):
    assert get_history().json() == []
    fake_llm("SELECT track_id FROM track ORDER BY track_id")
    ask("List all tracks")
    fake_llm("DROP TABLE artist")
    ask("Drop it")
    blocked, ran = get_history().json()
    assert (blocked["status"], blocked["question"]) == ("blocked", "Drop it") and blocked["reason"]
    assert (ran["status"], ran["rows"], len(ran["result"]["rows"])) == ("ran", 1000, 50)
    assert "session_id" not in ran


def test_history_is_only_for_its_own_session(fake_llm):
    fake_llm("SELECT 1 AS n")
    ask()
    pipeline.answer("Asked without a session")
    assert get_history({"X-Session-Id": str(uuid4())}).json() == []
    assert len(get_history().json()) == 1


def test_history_leaves_out_the_second_version(monkeypatch):
    monkeypatch.setattr(pipeline, "MULTI_QUERY", True)
    monkeypatch.setattr(pipeline, "generate_sql", lambda system, question, skip="": SQLReply(
        answerable=True, interpretations=[], sql="SELECT 1 AS n", explanation="Why", confidence=0.9,
        tables=[], columns=[]))
    ask()
    sources = [json.loads(line)["source"] for line in audit.AUDIT_LOG.read_text(encoding="utf-8").splitlines()]
    assert sources == ["question", "second_version"]
    assert [entry["source"] for entry in get_history().json()] == ["question"]


def test_history_skips_broken_lines(fake_llm):
    fake_llm("SELECT 1 AS n")
    ask()
    with open(audit.AUDIT_LOG, "a", encoding="utf-8") as file:
        file.write('{"session_id": "cut o\n')
    assert len(get_history().json()) == 1


@pytest.mark.parametrize("headers", [{}, {"X-Session-Id": "1"}])
def test_a_valid_session_id_is_required(headers):
    for response in (get_history(headers), ask(headers=headers)):
        assert (response.status_code, response.json()["status"]) == (422, "error")
        assert "X-Session-Id" in response.json()["message"]
