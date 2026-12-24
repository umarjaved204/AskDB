"""Multi-query validation: do two SQL versions, written by different models, return the same result?"""
import math
from datetime import datetime, time
from itertools import islice, product
from typing import NamedTuple

import pandas as pd

ROUNDING = 0.00501  # one version may round to cents where the other does not
MAX_PAIRINGS = 1000


class SecondVersion(NamedTuple):
    sql: str  # what ran, with the row limit
    data: pd.DataFrame | None  # None: the second model says that the database cannot answer the question
    difference: str | None  # a short explanation for the user; None: both versions agree


def _comparable(value: object) -> float | str | None:
    """The same form for 2, 2.0, Decimal("2") and "2", and for a date with and without a time of 00:00."""
    if value is None:
        return None
    if isinstance(value, datetime) and value.time() == time():
        value = value.date()
    try:
        return float(str(value))
    except ValueError:
        return str(value)


def _columns(data: pd.DataFrame) -> list[list]:
    """The columns without ids, because one version often adds the id of what the other one names."""
    kept = [position for position, name in enumerate(map(str, data.columns))
            if name != "id" and not name.endswith("_id")] or range(data.shape[1])
    return [[_comparable(value) for value in data.iloc[:, position]] for position in kept]


def _sort_key(row: tuple) -> tuple[list, list]:
    # Text first: numbers that differ only in rounding could put the rows in another order.
    return ([(cell is not None, str(cell)) for cell in row if not isinstance(cell, float)],
            [cell for cell in row if isinstance(cell, float)])


def _same_cell(a: float | str | None, b: float | str | None) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, abs_tol=ROUNDING)
    return a == b


def _same_rows(first: list[tuple], second: list[tuple]) -> bool:
    """In any order. Both lists have the same length."""
    return all(_same_cell(a, b)
               for row, other in zip(sorted(first, key=_sort_key), sorted(second, key=_sort_key))
               for a, b in zip(row, other))


def _same_values(narrow: list[list], wide: list[list]) -> bool:
    """Whether every narrow column is also in the wide result, with the same values next to each other."""
    # A full name in one version can be a first and a last name in the other.
    wide = wide + [[f"{a} {b}" for a, b in zip(left, right)] for left, right in zip(wide, wide[1:])]
    matches = [[column for column in wide if _same_rows(list(zip(wanted)), list(zip(column)))] for wanted in narrow]
    # shortcut: tries 1000 pairings, raise it if results with many identical columns are reported as different
    return any(_same_rows(list(zip(*narrow)), list(zip(*pairing)))
               for pairing in islice(product(*matches), MAX_PAIRINGS))


def find_difference(first: pd.DataFrame, second: pd.DataFrame) -> str | None:
    """Explain how the results differ, or return None. Column names, extra columns and row order do not count."""
    if len(first) != len(second):
        return f"A second version of the query returned a different number of rows: {len(second)} instead of {len(first)}."
    narrow, wide = sorted((_columns(first), _columns(second)), key=len)
    if not _same_values(narrow, wide):
        return "A second version of the query returned different values."
    return None
