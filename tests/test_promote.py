"""The review script. The SQL runs on the real database; the files are temporary."""
import json

import pytest

import promote
from askdb import feedback

SQL = "SELECT name FROM artist WHERE artist_id = 1"
LIMITED = SQL + "\nLIMIT 1000"


@pytest.fixture
def review(monkeypatch, tmp_path):
    """Save one mark, type the answers and return the example queries, the eval cases and what is left to review."""
    examples, questions = tmp_path / "examples.jsonl", tmp_path / "questions.jsonl"
    examples.touch()
    questions.touch()
    monkeypatch.setattr(promote, "EXAMPLES_FILE", examples)
    monkeypatch.setattr(promote, "QUESTIONS_FILE", questions)

    def run(correct, *typed, question="Who is artist 1?", sql=LIMITED):
        feedback.save("1", question=question, sql=sql, edited=False, correct=correct)
        answers = iter(typed)
        monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
        promote.main()
        assert not list(answers)
        return *([json.loads(line) for line in path.read_text().splitlines()] for path in (examples, questions)), \
            len(feedback.read_unreviewed())
    return run


def test_correct_becomes_an_example_without_the_added_limit(review):
    assert review(True, "p", "y") == ([{"question": "Who is artist 1?", "sql": SQL}], [], 0)


def test_incorrect_becomes_an_eval_case_with_the_typed_sql(review):
    case = {"question": "Who is artist 1?", "sql": "SELECT name\nFROM artist WHERE artist_id = 2",
            "category": "feedback", "expects": "rows", "rows": [["Accept"]]}
    assert review(False, "p", "SELECT name", "FROM artist WHERE artist_id = 2", "", "y") == ([], [case], 0)


def test_incorrect_can_expect_a_clarification(review):
    case = {"question": "Who is artist 1?", "category": "ambiguous", "expects": "clarification"}
    assert review(False, "p", "clarification", "", "y") == ([], [case], 0)


@pytest.mark.parametrize("typed, left", [(["p", ""], 1), (["r"], 0), ([""], 1), (["q"], 1)])
def test_nothing_is_added_without_a_yes(review, typed, left):
    assert review(True, *typed) == ([], [], left)


@pytest.mark.parametrize("sql", ["DROP TABLE artist", "SELECT email FROM customer", "SELECT name FROM artist WHERE FALSE"])
def test_unsafe_or_empty_sql_is_not_added(review, sql):
    assert review(True, "p", sql=sql) == ([], [], 1)


def test_test_questions_never_become_examples(review):
    assert review(True, "p", question="which 3 genres brought in the most revenue") == ([], [], 1)


def test_a_question_is_added_only_once(review):
    review(True, "p", "y")
    examples, questions, left = review(False, "p")
    assert len(examples) == 1 and not questions and left == 1


def test_hidden_characters_are_shown():
    assert promote.clean("a\x1b[2Kb\u202e\nc") == "a\\x1b[2Kb\\u202e\nc"
