"""Confidence score: one number from 0 to 100 out of all the checks on an answer."""
from typing import NamedTuple

import sqlglot
from sqlglot import exp

from askdb.config import CONFIDENCE_WEIGHTS, DIFFERENT_CAP, LOW_CONFIDENCE, NOT_CHECKED_CAP
from askdb.validation.backtranslate import BackTranslation

VERDICT_SIGNALS = {"same": 1.0, "partly": 0.5, "different": 0.0}


class Confidence(NamedTuple):
    score: int  # 0 to 100
    signals: dict[str, float | None]  # one per weight, 0 to 1; None: missing or off, so not in the score

    @property
    def low(self) -> bool:
        return self.score < LOW_CONFIDENCE


def _schema_coverage(sql: str, schema: dict[str, dict[str, str]], shown: dict[str, dict[str, str]]) -> float | None:
    """Share of the tables used that the LLM was shown. It knows this sample database, so it can name others."""
    tables = {table.name.lower() for table in sqlglot.parse_one(sql, dialect="postgres").find_all(exp.Table)}
    used = tables & schema.keys()  # without WITH queries and functions
    return len(used & shown.keys()) / len(used) if used else None


def score_confidence(sql: str, schema: dict[str, dict[str, str]], shown: dict[str, dict[str, str]],
                     back_translation: BackTranslation | None, warnings: list[str] | None,
                     agrees: bool | None) -> Confidence:
    """Score SQL that ran. The schema is the full one, and shown is the part of it in the prompt.
    Agrees: whether a second version of the SQL gave the same result."""
    signals = {
        "back_translation": VERDICT_SIGNALS[back_translation.verdict] if back_translation else None,
        "multi_query": None if agrees is None else float(agrees),
        "sanity": None if warnings is None else max(0.0, 1 - len(warnings) / 2),  # two warnings leave nothing
        "schema_coverage": _schema_coverage(sql, schema, shown),
        "syntax": 1.0,  # it ran
    }
    present = {name: value for name, value in signals.items() if value is not None}
    score = 100 * (sum(CONFIDENCE_WEIGHTS[name] * value for name, value in present.items())
                   / sum(CONFIDENCE_WEIGHTS[name] for name in present))
    if back_translation is None:
        score = min(score, NOT_CHECKED_CAP)
    elif back_translation.verdict == "different":
        score = min(score, DIFFERENT_CAP)
    return Confidence(int(score), signals)  # rounded down, so that 59.9 still warns
