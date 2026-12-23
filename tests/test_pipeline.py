"""Pipeline tests. No network: the LLM is replaced with a fake."""
import pytest
from sqlalchemy.exc import OperationalError

from askdb import pipeline
from askdb.generate import SQLReply


def reply(sql, interpretations=(), answerable=True):
    return SQLReply(answerable=answerable, interpretations=list(interpretations), sql=sql, explanation="Why",
                    confidence=0.9, tables=["artist"], columns=[])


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


def test_answer_has_sql_columns_and_rows(fake_llm):
    sql = "SELECT artist_id AS id, name FROM artist WHERE artist_id = 1"
    fake_llm(sql)
    assert pipeline.answer("Who is artist 1?") == (reply(sql), ["id", "name"], [(1, "AC/DC")])


def test_ambiguous_question_lists_interpretations_and_runs_nothing(fake_llm):
    fake_llm("SELECT not_a_column FROM artist", ["Who spent the most?", "Who ordered the most?"])
    assert pipeline.answer("Who is best?") == pipeline.Clarification(["Who spent the most?", "Who ordered the most?"])


def test_a_single_interpretation_is_answered(fake_llm):
    fake_llm("SELECT name FROM artist WHERE artist_id = 1", ["Who is artist 1?"])
    assert pipeline.answer("Who is artist 1?").rows == [("AC/DC",)]


def test_unanswerable_question_runs_nothing(fake_llm):
    fake_llm("SELECT not_a_column FROM artist", [], False)
    with pytest.raises(pipeline.QueryError, match="cannot answer"):
        pipeline.answer("What is the weather in Berlin?")


def test_no_matching_rows_is_a_normal_answer(fake_llm):
    fake_llm("SELECT name FROM artist WHERE artist_id = -1")
    result = pipeline.answer("Who is artist -1?")
    assert (result.columns, result.rows) == (["name"], [])


def test_percent_and_colon_in_sql_are_kept(fake_llm):
    fake_llm("SELECT name, ':x' FROM artist WHERE name LIKE '%C/D%'")
    assert pipeline.answer("Who has C/D in the name?").rows == [("AC/DC", ":x")]


@pytest.mark.parametrize("sql", [
    "SELECT secret_detail FROM artist",
    "DELETE FROM artist -- secret_detail",
    "SELECT 1; SELECT 'secret_detail'",
])
def test_failed_sql_gives_a_friendly_error(fake_llm, sql):
    fake_llm(sql)
    with pytest.raises(pipeline.QueryError) as error:
        pipeline.answer("anything")
    assert "secret_detail" not in str(error.value)


def test_database_down_gives_a_friendly_error(monkeypatch):
    def fail():
        raise OperationalError("secret_detail", None, Exception("secret_detail"))
    monkeypatch.setattr(pipeline, "connect", fail)
    with pytest.raises(pipeline.QueryError, match="unavailable") as error:
        pipeline.answer("anything")
    assert "secret_detail" not in str(error.value)
