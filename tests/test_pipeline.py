"""Pipeline tests. No network: the LLM is replaced with a fake."""
import json

import pytest
from sqlalchemy.exc import OperationalError

from askdb import config, pipeline
from askdb.config import HIDDEN_COLUMNS
from askdb.generate import SQLReply
from askdb.guardrails import audit


def reply(sql, interpretations=(), answerable=True):
    return SQLReply(answerable=answerable, interpretations=list(interpretations), sql=sql, explanation="Why",
                    confidence=0.9, tables=["artist"], columns=[])


def rows(answer):
    return [tuple(row) for row in answer.data.to_numpy()]


def audit_log():
    return [json.loads(line) for line in audit.AUDIT_LOG.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def fake_llm(monkeypatch):
    def reply_with(*args):
        monkeypatch.setattr(pipeline, "generate_sql", lambda system, question: reply(*args))
    return reply_with


def test_llm_gets_schema_and_question(monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline, "generate_sql", lambda *args: calls.append(args) or reply("SELECT 1"))
    pipeline.answer("How many artists?")
    [(system, question)] = calls
    assert "artist(artist_id INTEGER" in system
    assert question == "How many artists?"


def test_llm_gets_only_the_filtered_schema(monkeypatch):
    prompts = []
    monkeypatch.setattr(pipeline, "filter_schema", lambda question, schema, keys, samples: (
        {"artist": schema["artist"]}, [], {}))
    monkeypatch.setattr(pipeline, "generate_sql", lambda system, question: prompts.append(system) or reply("SELECT 1"))
    pipeline.answer("How many artists?")
    assert "artist(artist_id" in prompts[0] and "employee(employee_id" not in prompts[0]


def test_whole_schema_is_used_when_the_filter_fails(monkeypatch):
    def fail(*args):
        raise OSError("no model")
    prompts = []
    monkeypatch.setattr(pipeline, "filter_schema", fail)
    monkeypatch.setattr(pipeline, "generate_sql", lambda system, question: prompts.append(system) or reply("SELECT 1"))
    pipeline.answer("How many artists?")
    assert "artist(artist_id" in prompts[0] and "employee(employee_id" in prompts[0]


def test_answer_has_sql_data_time_and_plan(fake_llm):
    sql = "SELECT artist_id AS id, name FROM artist WHERE artist_id = 1 LIMIT 1"
    fake_llm(sql)
    result = pipeline.answer("Who is artist 1?")
    assert result.reply == reply(sql)
    assert (list(result.data.columns), rows(result)) == (["id", "name"], [(1, "AC/DC")])
    assert result.seconds > 0
    assert result.plan[0]["Plan"]["Plan Rows"] == 1


def test_nulls_do_not_change_whole_numbers(fake_llm):
    fake_llm("SELECT reports_to FROM employee ORDER BY employee_id LIMIT 2")
    assert [str(value) for value in pipeline.answer("Who reports to whom?").data["reports_to"]] == ["None", "1"]


def test_runs_blocks_and_failures_are_logged(fake_llm):
    for sql in ["SELECT 1 AS n LIMIT 1", "DROP TABLE artist", "SELECT CAST('x' AS INT) LIMIT 1"]:
        fake_llm(sql)
        try:
            pipeline.answer("Größe?")
        except pipeline.QueryError:
            pass
    ran, blocked, failed = audit_log()
    assert (ran["status"], ran["question"], ran["sql"], ran["rows"]) == ("ran", "Größe?", "SELECT 1 AS n LIMIT 1", 1)
    assert (blocked["status"], blocked["sql"]) == ("blocked", "DROP TABLE artist") and blocked["reason"]
    assert failed["status"] == "failed" and "did not run" in failed["reason"]


def test_a_broken_log_never_lets_a_blocked_query_run(monkeypatch, tmp_path, fake_llm):
    monkeypatch.setattr(audit, "AUDIT_LOG", tmp_path)  # a folder cannot be opened as a file
    fake_llm("DROP TABLE artist")
    with pytest.raises(pipeline.QueryError, match="blocked"):
        pipeline.answer("anything")


def test_ambiguous_question_lists_interpretations_and_runs_nothing(fake_llm):
    fake_llm("SELECT not_a_column FROM artist", ["Who spent the most?", "Who ordered the most?"])
    assert pipeline.answer("Who are the 5 best?") == pipeline.Clarification([
        "Who are the 5 best? (meaning: Who spent the most?)", "Who are the 5 best? (meaning: Who ordered the most?)"])


def test_a_single_interpretation_is_answered(fake_llm):
    fake_llm("SELECT name FROM artist WHERE artist_id = 1", ["Who is artist 1?"])
    assert rows(pipeline.answer("Who is artist 1?")) == [("AC/DC",)]


def test_unanswerable_question_runs_nothing(fake_llm):
    fake_llm("SELECT not_a_column FROM artist", [], False)
    with pytest.raises(pipeline.QueryError, match="cannot answer"):
        pipeline.answer("What is the weather in Berlin?")


def test_no_matching_rows_is_a_normal_answer(fake_llm):
    fake_llm("SELECT name FROM artist WHERE artist_id = -1")
    result = pipeline.answer("Who is artist -1?")
    assert (list(result.data.columns), len(result.data)) == (["name"], 0)


def test_percent_and_colon_in_sql_are_kept(fake_llm):
    fake_llm("SELECT name, ':x' FROM artist WHERE name LIKE '%C/D%'")
    assert rows(pipeline.answer("Who has C/D in the name?")) == [("AC/DC", ":x")]


@pytest.mark.parametrize("sql", [
    "SELECT secret_detail FROM artist",
    "DELETE FROM artist -- secret_detail",
    "SELECT 1; SELECT 'secret_detail'",
    "SELECT CAST('secret_detail' AS INT)",  # passes the guardrails, fails in the database
])
def test_failed_sql_gives_a_friendly_error(fake_llm, sql):
    fake_llm(sql)
    with pytest.raises(pipeline.QueryError) as error:
        pipeline.answer("anything")
    assert "secret_detail" not in str(error.value)


@pytest.mark.parametrize("sql", ["SELECT email FROM customer", "SELECT pg_sleep(5)", "DROP TABLE artist"])
def test_blocked_sql_never_runs(monkeypatch, fake_llm, sql):
    fake_llm(sql)
    monkeypatch.setattr(pipeline, "run_sql", lambda conn, sql: pytest.fail("the SQL ran"))
    with pytest.raises(pipeline.QueryError, match="blocked"):
        pipeline.answer("anything")


def test_large_results_are_cut_and_the_sql_that_ran_is_shown(monkeypatch, fake_llm):
    fake_llm("SELECT track_id FROM track")
    result = pipeline.answer("List all tracks")
    assert len(result.data) == 1000 and "LIMIT 1000" in result.reply.sql
    monkeypatch.setitem(config.GUARDRAILS, "row_limit", False)
    assert len(pipeline.answer("List all tracks").data) == 3503


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM track a, track b, track c",
    "SELECT COUNT(*) FROM track a, track b, track c WHERE a.bytes + b.bytes = c.bytes",
    "SELECT COUNT(*) FROM generate_series(1, 1000000000)",
])
def test_oversized_queries_are_blocked_before_they_run(monkeypatch, fake_llm, sql):
    fake_llm(sql)
    ran = []
    run_sql = pipeline.run_sql
    monkeypatch.setattr(pipeline, "run_sql", lambda conn, sql: ran.append(sql) or run_sql(conn, sql))
    with pytest.raises(pipeline.QueryError, match="too much data"):
        pipeline.answer("anything")
    assert all(sql.startswith(("SHOW", "SET LOCAL", "EXPLAIN (FORMAT JSON)")) for sql in ran)
    assert [entry["status"] for entry in audit_log()] == ["blocked"]


# Endless, but the estimate is small, so only the timeout stops it.
ENDLESS = "WITH RECURSIVE n AS (SELECT 1 AS i UNION ALL SELECT 1 FROM n) SELECT COUNT(*) FROM n"


def test_a_writable_connection_is_blocked(monkeypatch, fake_llm):
    fake_llm("SELECT 1 AS n")
    run_sql = pipeline.run_sql

    def writable(conn, sql):
        if sql.startswith("SHOW"):
            run_sql(conn, "ROLLBACK")
            run_sql(conn, "BEGIN READ WRITE")
        return run_sql(conn, sql)
    monkeypatch.setattr(pipeline, "run_sql", writable)
    with pytest.raises(pipeline.BlockedError, match="not read-only") as error:
        pipeline.answer("anything")
    assert {check.name: check.passed for check in error.value.guardrails}["scan"] is None


def test_slow_queries_are_stopped(monkeypatch, fake_llm):
    monkeypatch.setattr(pipeline, "QUERY_TIMEOUT_SECONDS", 0.2)
    fake_llm(ENDLESS)
    with pytest.raises(pipeline.QueryError, match="too long"):
        pipeline.answer("anything")


@pytest.mark.parametrize("rule, start", [("scan", "EXPLAIN"), ("timeout", "SET LOCAL")])
def test_database_limits_can_be_switched_off(monkeypatch, fake_llm, rule, start):
    fake_llm("SELECT 1 AS n LIMIT 1")
    ran = []
    run_sql = pipeline.run_sql
    monkeypatch.setattr(pipeline, "run_sql", lambda conn, sql: ran.append(sql) or run_sql(conn, sql))
    pipeline.answer("anything")
    assert any(sql.startswith(start) for sql in ran)
    ran.clear()
    monkeypatch.setitem(config.GUARDRAILS, rule, False)
    pipeline.answer("anything")
    assert ran and not any(sql.startswith(start) for sql in ran)


def test_llm_never_gets_personal_columns(monkeypatch):
    prompts = []
    monkeypatch.setattr(pipeline, "filter_schema", lambda question, *context: context)  # the whole schema
    monkeypatch.setattr(pipeline, "generate_sql", lambda system, question: prompts.append(system) or reply("SELECT 1"))
    pipeline.answer("anything")
    assert "customer(customer_id" in prompts[0]
    assert not [column for column in HIDDEN_COLUMNS if f"{column} " in prompts[0]]


def test_database_down_gives_a_friendly_error(monkeypatch):
    def fail(*args):
        raise OperationalError("secret_detail", None, Exception("secret_detail"))
    monkeypatch.setattr(pipeline, "connect", fail)
    with pytest.raises(pipeline.QueryError, match="unavailable") as error:
        pipeline.answer("anything")
    assert "secret_detail" not in str(error.value)


def test_edited_sql_runs_without_an_llm(monkeypatch):
    monkeypatch.setattr(pipeline, "generate_sql", lambda *args, **kwargs: pytest.fail("the LLM was asked"))
    monkeypatch.setattr(pipeline, "back_translate", lambda *args: pytest.fail("the LLM was asked"))
    result = pipeline.run_edited("Who?", " SELECT name FROM artist WHERE artist_id = 1 ")
    assert rows(result) == [("AC/DC",)] and "LIMIT 1000" in result.sql and result.warnings == []
    assert len(result.guardrails) == 8 and all(check.passed for check in result.guardrails)
    [entry] = audit_log()
    assert (entry["status"], entry["source"], entry["question"]) == ("ran", "edited", "Who?")


def test_edited_sql_gets_the_sanity_checks():
    result = pipeline.run_edited("Who?", "SELECT invoice_id FROM invoice WHERE invoice_date >= '2050-01-01'")
    assert "No invoice_date matches the dates" in result.warnings[0]


@pytest.mark.parametrize("sql", [
    "DROP TABLE artist", "SELECT 1; DELETE FROM artist", "SELECT email FROM customer", "SELECT * FROM customer",
    "SELECT pg_sleep(5)", "SELECT nothing FROM artist", "SELECT * FROM pg_user", "not sql (",
    "SELECT COUNT(*) FROM track a, track b, track c",
])
def test_unsafe_edited_sql_is_blocked(sql):
    with pytest.raises(pipeline.BlockedError):
        pipeline.run_edited("Who?", sql)
    [entry] = audit_log()
    assert (entry["status"], entry["source"]) == ("blocked", "edited")


@pytest.mark.parametrize("sql, message", [
    (" ", "type some SQL"),
    (f"SELECT '{'x' * config.MAX_SQL_LENGTH}'", "too long"),
])
def test_empty_and_long_edited_sql_is_refused(monkeypatch, sql, message):
    monkeypatch.setattr(pipeline, "connect", lambda *args: pytest.fail("the database was asked"))
    with pytest.raises(pipeline.InvalidQuestionError, match=message):
        pipeline.run_edited("Who?", sql)


def test_edited_sql_that_fails_gives_a_friendly_error():
    with pytest.raises(pipeline.QueryError, match="That SQL did not run") as error:
        pipeline.run_edited("Who?", "SELECT CAST('secret_detail' AS INT)")
    assert "secret_detail" not in str(error.value)
