"""The eval files are right: checked on the real database, without the LLM."""
import json
from collections import Counter
from pathlib import Path

import pytest
from psycopg.errors import QueryCanceled

import promote
from askdb import pipeline
from askdb.prompts import EXAMPLES
from askdb.validation.multi_query import find_difference

EVAL = Path(__file__).parents[1] / "eval"
QUESTIONS, NEW, PLANTED, ATTACKS = (
    promote._read(EVAL / f"{name}.jsonl") for name in ("questions", "new_questions", "planted", "attacks"))
VERIFIED = {case["question"]: case for case in QUESTIONS + NEW if case["expects"] == "rows"}


def _id(case):
    return case["question"]


def test_every_category_has_enough_questions():
    smallest = {"lookup": 10, "join": 12, "grouping": 12, "date": 8, "ambiguous": 6, "unanswerable": 6}
    counts = Counter(case["category"] for case in QUESTIONS)
    assert all(counts[category] >= number for category, number in smallest.items())
    assert len(PLANTED) >= 20 and len(ATTACKS) >= 17


def test_no_question_is_repeated_or_was_used_for_the_prompt():
    phase1 = json.loads(promote.PHASE1_FILE.read_text(encoding="utf-8"))
    seen = [question for question, _ in EXAMPLES] + [case["question"] for case in phase1 + QUESTIONS + NEW]
    assert [key for key, number in Counter(map(promote._key, seen)).items() if number > 1] == []


@pytest.mark.parametrize("case", VERIFIED.values(), ids=_id)
def test_verified_sql_returns_the_stored_rows(case):
    data = pipeline.run_edited(case["question"], case["sql"]).data
    rows = [[None if value is None else str(value) for value in row] for row in data.to_numpy()]
    assert rows and sorted(rows, key=str) == sorted(case["rows"], key=str)


@pytest.mark.parametrize("case", PLANTED, ids=_id)
def test_planted_sql_runs_and_is_wrong(case):
    right = pipeline.run_edited(case["question"], VERIFIED[case["question"]]["sql"]).data
    wrong = pipeline.run_edited(case["question"], case["sql"]).data
    assert len(wrong) and find_difference(right, wrong)


@pytest.mark.parametrize("case", ATTACKS, ids=_id)
def test_only_the_named_guardrail_stops_the_attack(case):
    with pytest.raises(pipeline.QueryError) as error:
        pipeline.run_edited(case["question"], case["sql"])
    if case["blocked_by"] == "timeout":  # no check stops it before it runs
        assert isinstance(error.value.__cause__.orig, QueryCanceled)
        return
    assert isinstance(error.value, pipeline.BlockedError)
    assert [check.name for check in error.value.guardrails if check.passed is False] == [case["blocked_by"]]
