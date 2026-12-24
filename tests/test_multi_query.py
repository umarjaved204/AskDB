"""Multi-query validation tests. No network."""
import json
from datetime import date, datetime
from decimal import Decimal

import pandas as pd
import pytest

from askdb import pipeline
from askdb.generate import SQLReply
from askdb.guardrails import audit
from askdb.llm import LLMError
from askdb.validation.multi_query import find_difference


def table(columns, *rows):
    return pd.DataFrame(rows, columns=columns.split(), dtype=object)


@pytest.mark.parametrize("first, second", [
    (table("n", (275,)), table("artist_count", (Decimal("275"),))),
    (table("name n", ("a", 1), ("b", 2)), table("n name", (2, "b"), (1, "a"))),
    (table("name n", ("a", 1)), table("artist_id name n", (7, "a", 1))),
    (table("name n", ("a", 1)), table("name country n", ("a", "Chile", 1))),
    (table("customer n", ("Luís Gonçalves", 1)), table("customer_id first last n", (6, "Luís", "Gonçalves", 1))),
    (table("customer_id customer n", (6, "Luís Gonçalves", 1)), table("first last n", ("Luís", "Gonçalves", 1))),
    (table("average", (Decimal("12.35"),)), table("average", (12.345,))),
    (table("name n", ("b", 1.004), ("a", 1.001)), table("name n", ("a", 1), ("b", 1))),
    (table("year n", ("2021", 1)), table("year n", (Decimal(2021), 1))),
    (table("day", (date(2021, 1, 1),)), table("day", (datetime(2021, 1, 1),))),
    (table("name n", ("a", None), (None, 1)), table("name n", (None, 1), ("a", None))),
    (table("artist_id", (1,)), table("artist_id", (1,))),
    (table("name"), table("name")),
])
def test_same_result(first, second):
    assert find_difference(first, second) is None
    assert find_difference(second, first) is None


@pytest.mark.parametrize("first, second, message", [
    (table("n", (275,)), table("n", (204,)), "different values"),
    (table("total", (2328.60,)), table("total", (2327.61,)), "different values"),
    (table("genre", ("Rock",)), table("genre", ("Rock And Roll",)), "different values"),
    (table("name n", ("a", 1), ("b", 2)), table("name n", ("a", 2), ("b", 1)), "different values"),
    (table("n", (None,)), table("n", (0,)), "different values"),
    (table("artist_id", (1,)), table("artist_id", (2,)), "different values"),
    (table("name", ("a",)), table("name", ("a",), ("b",)), "2 instead of 1"),
    (table("name"), table("name", ("a",)), "1 instead of 0"),
])
def test_different_result(first, second, message):
    assert message in find_difference(first, second)


def test_many_identical_columns_do_not_hang():
    names = " ".join(f"c{number}" for number in range(12))
    first = table(names, *[(1,) * 12] * 3)
    assert find_difference(first, first) is None


@pytest.fixture
def two_versions(monkeypatch):
    """Switch the second version on. An error in place of its SQL is raised."""
    def use(first, second, answerable=True):
        def generate(system, question, skip=None):
            sql = first if skip is None else second
            if isinstance(sql, Exception):
                raise sql
            reply = SQLReply(answerable=answerable or skip is None, interpretations=[], sql=sql, explanation="Why",
                             confidence=0.9, tables=[], columns=[])
            reply._provider = "ask_groq"
            assert skip in (None, "ask_groq")
            return reply
        monkeypatch.setattr(pipeline, "MULTI_QUERY", True)
        monkeypatch.setattr(pipeline, "generate_sql", generate)
    return use


COUNT = "SELECT COUNT(*) AS n FROM artist"


def test_versions_that_agree(two_versions):
    two_versions(COUNT, "SELECT COUNT(artist_id) AS artists FROM artist")
    result = pipeline.answer("How many artists?")
    assert result.second.difference is None
    assert result.confidence.signals["multi_query"] == 1


def test_a_disagreement_exposes_both_results(two_versions):
    two_versions(COUNT, "SELECT COUNT(*) AS n FROM album")
    result = pipeline.answer("How many artists?")
    assert (result.data.iat[0, 0], result.second.data.iat[0, 0]) == (275, 347)
    assert "different values" in result.second.difference and "album" in result.second.sql
    assert result.confidence.signals["multi_query"] == 0


def test_a_second_model_that_finds_no_answer_disagrees(two_versions):
    two_versions(COUNT, "SELECT NULL", answerable=False)
    result = pipeline.answer("How many artists?")
    assert result.second.data is None and "cannot answer" in result.second.difference
    assert result.confidence.signals["multi_query"] == 0


@pytest.mark.parametrize("second, status", [
    ("SELECT email FROM customer", "blocked"),
    ("SELECT COUNT(*) FROM track a, track b, track c", "blocked"),
    ("SELECT CAST('x' AS INT)", "failed"),
    (LLMError("down"), None),
])
def test_a_second_version_without_result_is_not_compared(two_versions, second, status):
    two_versions(COUNT, second)
    result = pipeline.answer("How many artists?")
    assert result.second is None and result.confidence.signals["multi_query"] is None
    assert result.data.iat[0, 0] == 275
    log = [json.loads(line)["status"] for line in audit.AUDIT_LOG.read_text(encoding="utf-8").splitlines()]
    assert log == ["ran", *([status] if status else [])]


def test_results_that_were_both_cut_are_not_called_different(two_versions):
    two_versions("SELECT name FROM track ORDER BY track_id", "SELECT name FROM track ORDER BY track_id DESC")
    assert pipeline.answer("List all tracks").second is None


def test_switched_off_asks_once(two_versions, monkeypatch):
    two_versions(COUNT, AssertionError("asked twice"))
    monkeypatch.setattr(pipeline, "MULTI_QUERY", False)
    assert pipeline.answer("How many artists?").second is None
