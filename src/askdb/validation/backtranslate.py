"""Back-translation: what question does the SQL answer, and is it the one that was asked?"""
import json
import logging
from typing import Literal, NamedTuple

import sqlglot
from pydantic import BaseModel, Field

from askdb.config import DB_NAME
from askdb.llm import ask_llm
from askdb.prompts import build_back_translate_prompt, build_compare_prompt

log = logging.getLogger(__name__)


class SQLQuestion(BaseModel):
    """The question that the SQL answers."""

    question: str = Field(min_length=1, description="One plain question, without SQL or column names")


class Comparison(BaseModel):
    """Whether two questions ask for the same thing."""

    # Before the verdict, so that the model looks for differences before it decides.
    differences: list[str] = Field(description="Each difference that changes the answer, in a few plain words")
    verdict: Literal["same", "partly", "different"]


class BackTranslation(NamedTuple):
    question: str  # what the SQL answers
    verdict: str  # same, partly or different
    differences: list[str]


def compare_questions(asked: str, answered: str, database: str = DB_NAME) -> Comparison:
    """An LLM decides: embedding similarity rates "most" and "fewest" as nearly the same question."""
    return ask_llm(build_compare_prompt(database),
                   json.dumps({"asked": asked, "answered": answered}, ensure_ascii=False), Comparison)


def back_translate(question: str, sql: str, schema: str, database: str = DB_NAME) -> BackTranslation | None:
    """Compare the question with the one the SQL answers. None means not checked: the result is still shown."""
    try:
        # A comment could repeat the question, and the first call must not see it.
        bare_sql = sqlglot.parse(sql, dialect="postgres")[0].sql(dialect="postgres", comments=False)
        answered = ask_llm(build_back_translate_prompt(schema, database), bare_sql, SQLQuestion).question
        comparison = compare_questions(question, answered, database)
    except Exception:
        log.exception("Back-translation failed")
        return None
    return BackTranslation(answered, comparison.verdict, comparison.differences)


if __name__ == "__main__":  # live check of the judge: python -m askdb.validation.backtranslate
    from pathlib import Path

    from askdb.db import connect
    from askdb.llm import LLMError
    from askdb.prompts import describe_schema
    from askdb.schema import get_foreign_keys, get_sample_values, get_schema

    pairs = json.loads((Path(__file__).parents[3] / "tests/fixtures/question_pairs.json").read_text(encoding="utf-8"))
    correct = failed = 0
    for pair in pairs:
        try:
            result = compare_questions(pair["asked"], pair["answered"])
        except LLMError:
            failed += 1
            print(f"NOT CHECKED  {pair['asked']} | {pair['answered']}")
            continue
        correct += result.verdict == pair["expected"]
        print(f"{'OK   ' if result.verdict == pair['expected'] else 'WRONG'} expected {pair['expected']}, "
              f"got {result.verdict}: {pair['asked']} | {pair['answered']} {result.differences}")
    print(f"\nThe judge classified {correct} of {len(pairs)} pairs correctly ({failed} not checked).\n")

    with connect() as conn:
        schema = describe_schema(get_schema(conn), get_foreign_keys(conn), get_sample_values(conn))
    for order in ("DESC", "ASC"):  # the right SQL, then a deliberately wrong translation
        sql = ("SELECT artist.name, SUM(invoice_line.quantity) AS units FROM invoice_line "
               "JOIN track ON track.track_id = invoice_line.track_id JOIN album ON album.album_id = track.album_id "
               "JOIN artist ON artist.artist_id = album.artist_id "
               f"GROUP BY artist.artist_id, artist.name ORDER BY units {order} LIMIT 5")
        print(f"Most-sold question, SQL ordered {order}: "
              f"{back_translate('Which 5 artists sold the most tracks?', sql, schema)}")
