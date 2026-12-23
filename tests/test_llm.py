"""Prompt and LLM tests. No network: the providers are replaced with fakes."""
import pytest

from askdb import llm
from askdb.config import HIDDEN_COLUMNS
from askdb.db import connect, run_sql
from askdb.prompts import EXAMPLES, build_system_prompt
from askdb.schema import get_foreign_keys, get_sample_values, get_schema


def fake(result):
    def ask(system, question):
        if isinstance(result, Exception):
            raise result
        return result
    ask.__name__ = "fake"
    return ask


def test_prompt_has_schema_and_joins_but_no_hidden_columns():
    with connect() as conn:
        prompt = build_system_prompt(get_schema(conn), get_foreign_keys(conn), get_sample_values(conn))
    assert "artist(artist_id INTEGER, name VARCHAR(120))" in prompt
    assert "album.artist_id = artist.artist_id" in prompt
    assert not [column for column in HIDDEN_COLUMNS if f"{column} " in prompt]
    assert "genre.name: 'Alternative', " in prompt
    assert "support rep: the employee" in prompt
    assert "Question: What was the revenue per year?" in prompt


@pytest.mark.parametrize("question, sql", EXAMPLES)
def test_example_queries_run_and_return_rows(question, sql):
    with connect() as conn:
        rows = run_sql(conn, sql).all()
    assert rows and None not in rows[0]


def test_both_revenue_formulas_in_the_glossary_agree():
    with connect() as conn:
        by_invoice = run_sql(conn, "SELECT SUM(total) FROM invoice").scalar()
        by_line = run_sql(conn, "SELECT SUM(unit_price * quantity) FROM invoice_line").scalar()
    assert by_invoice == by_line


@pytest.mark.parametrize("reply, sql", [
    ("SELECT 1", "SELECT 1"),
    ("```sql\nSELECT 1\n```", "SELECT 1"),
    ("```postgresql\nSELECT 1\n```", "SELECT 1"),
    ("```\nSELECT 1\n```", "SELECT 1"),
    ("```SELECT 1```", "SELECT 1"),
    ("```\nSELECT\n1\n```", "SELECT\n1"),
    ("Here it is:\n```sql\nSELECT 1\n```\nEnjoy", "SELECT 1"),
    (None, ""),
])
def test_clean_sql(reply, sql):
    assert llm.clean_sql(reply) == sql


@pytest.mark.parametrize("groq_result, expected", [
    ("SELECT 'groq'", "SELECT 'groq'"),
    (RuntimeError("rate limit"), "SELECT 'gemini'"),
    ("", "SELECT 'gemini'"),
])
def test_gemini_is_used_only_when_groq_gives_nothing(monkeypatch, groq_result, expected):
    monkeypatch.setattr(llm, "ask_groq", fake(groq_result))
    monkeypatch.setattr(llm, "ask_gemini", fake("SELECT 'gemini'"))
    assert llm.generate_sql("system", "question") == expected


def test_error_hides_details_when_both_fail(monkeypatch):
    monkeypatch.setattr(llm, "ask_groq", fake(RuntimeError("secret detail")))
    monkeypatch.setattr(llm, "ask_gemini", fake(RuntimeError("secret detail")))
    with pytest.raises(llm.LLMError) as error:
        llm.generate_sql("system", "question")
    assert "secret detail" not in str(error.value)
