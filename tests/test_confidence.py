"""Confidence score tests. No network."""
import pytest

from askdb import pipeline
from askdb.generate import SQLReply
from askdb.validation.backtranslate import BackTranslation
from askdb.validation.confidence import breakdown, score_confidence

SCHEMA = {"artist": {}, "album": {}}


def score(verdict, warnings, sql="SELECT name FROM artist", shown=SCHEMA, agrees=None):
    checked = BackTranslation("What?", verdict, []) if verdict else None
    return score_confidence(sql, SCHEMA, shown, checked, warnings, agrees)


@pytest.mark.parametrize("verdict, warnings, expected, low", [
    ("same", [], 100, False),  # multi-query is missing: the other weights count for 100
    ("same", ["a"], 86, False),  # 65 of 75
    ("same", None, 100, False),
    ("partly", [], 76, False),  # 57.5 of 75
    ("partly", ["a", "b"], 50, True),  # 37.5 of 75
    ("partly", ["a", "b", "c"], 50, True),  # never below 0 for one signal
    ("different", [], 40, True),  # 40 of 75 is 53, capped
    ("different", ["a", "b"], 26, True),  # 20 of 75, already below the cap
    (None, [], 70, False),  # 100, capped
    (None, ["a", "b"], 50, True),  # 20 of 40
    (None, None, 70, False),
])
def test_score(verdict, warnings, expected, low):
    result = score(verdict, warnings)
    assert (result.score, result.low) == (expected, low)


@pytest.mark.parametrize("verdict, agrees, expected", [
    ("same", True, 100), ("same", False, 75), ("partly", False, 57), ("different", True, 40),
])
def test_a_second_version_counts_for_25(verdict, agrees, expected):
    assert score(verdict, [], agrees=agrees).score == expected


@pytest.mark.parametrize("sql, expected", [
    ("SELECT 1 FROM Artist JOIN album USING (artist_id)", 0.5),
    ("WITH best AS (SELECT * FROM artist) SELECT * FROM best", 1),
    ("SELECT 1", None),
])
def test_schema_coverage_counts_tables_that_the_llm_was_shown(sql, expected):
    assert score("same", [], sql, {"artist": {}}).signals["schema_coverage"] == expected


def test_a_wrong_translation_scores_low_and_still_shows_the_result(monkeypatch):
    monkeypatch.setattr(pipeline, "generate_sql", lambda *args: SQLReply(
        answerable=True, interpretations=[], sql="SELECT COUNT(*) AS n FROM artist", explanation="Why",
        confidence=0.9, tables=[], columns=[]))
    monkeypatch.setattr(pipeline, "back_translate", lambda *args: BackTranslation("How many artists?", "different", []))
    result = pipeline.answer("How many albums?")
    assert result.confidence.low and result.confidence.score <= 40
    assert len(result.data) == 1


@pytest.mark.parametrize("verdict", [None, "same", "partly", "different"])
@pytest.mark.parametrize("warnings", [None, [], ["a"], ["a", "b"]])
@pytest.mark.parametrize("agrees", [None, True, False])
def test_the_breakdown_always_adds_up_to_the_score(verdict, warnings, agrees):
    for sql, shown in [("SELECT 1", SCHEMA), ("SELECT * FROM artist, album", SCHEMA),
                       ("SELECT * FROM artist, album", {"artist": {}}), ("SELECT * FROM artist", {})]:
        result = score(verdict, warnings, sql, shown, agrees)
        parts, cap = breakdown(result)
        assert sum(part.points or 0 for part in parts) - cap == result.score and cap >= 0
        assert sum(part.maximum or 0 for part in parts) == 100
        for part in parts:
            value = result.signals[part.name]
            assert (part.points is None) == (value is None)
            if value is not None:
                assert 0 <= part.points <= part.maximum
                assert value not in (0, 1) or part.points == part.maximum * value
