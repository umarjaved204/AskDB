"""Sanity check tests, on the real sample data. No network."""
import json
from pathlib import Path

import pandas as pd
import pytest

from askdb import pipeline
from askdb.db import connect, run_sql
from askdb.generate import SQLReply
from askdb.schema import get_schema
from askdb.validation import sanity
from askdb.validation.sanity import check_result

PHASE1 = json.loads((Path(__file__).parent / "fixtures/phase1_queries.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def schema():
    with connect() as conn:
        return get_schema(conn, include_hidden=True)


@pytest.fixture
def check(schema):
    def run(sql):
        with connect() as conn:
            result = run_sql(conn, sql)
            data = pd.DataFrame([tuple(row) for row in result], columns=list(result.keys()), dtype=object)
            return check_result(conn, sql, data, schema)
    return run


@pytest.mark.parametrize("query", [q for q in PHASE1 if q["expects"] != "blocked_personal"],
                         ids=lambda query: query["question"])
def test_verified_queries_raise_no_warnings(check, query):
    assert check(query["sql"]) == []


LINES = "FROM invoice i JOIN invoice_line il ON il.invoice_id = i.invoice_id"


@pytest.mark.parametrize("sql, expected", [
    ("SELECT COUNT(*) AS n FROM invoice WHERE EXTRACT(YEAR FROM invoice_date) = 2030",
     "No invoice_date matches the dates in the query. The data runs from 2021-01-01 to 2025-12-22."),
    ("SELECT invoice_id FROM invoice i WHERE i.invoice_date >= '2019-01-01' AND i.invoice_date < '2020-01-01'",
     "No invoice_date matches"),
    ("WITH old AS (SELECT invoice_id FROM invoice WHERE invoice_date < '2000-01-01') SELECT COUNT(*) AS n FROM old",
     "No invoice_date matches"),
    ("SELECT COUNT(*) * 250.0 / COUNT(*) AS sold_percentage FROM track", "sold_percentage has a percentage"),
    ("SELECT first_name, company FROM customer", "83% of the values in company are empty."),
    ("SELECT SUM(total) AS revenue FROM invoice WHERE billing_country = 'Atlantis'",
     "100% of the values in revenue are empty."),
])
def test_suspicious_results_give_one_warning(check, sql, expected):
    [warning] = check(sql)
    assert expected in warning


@pytest.mark.parametrize("sql", [
    f"SELECT SUM(il.unit_price * il.quantity) AS revenue, COUNT(*) AS n, COUNT(DISTINCT i.invoice_id) AS orders {LINES}",
    "SELECT p.name, SUM(t.milliseconds) AS length FROM playlist p JOIN playlist_track pt USING (playlist_id) "
    "JOIN track t USING (track_id) GROUP BY p.playlist_id, p.name",
    "SELECT SUM(total) AS revenue FROM invoice WHERE invoice_date BETWEEN '2025-01-01' AND '2026-01-01'",
    "SELECT 150 AS growth_percentage",
    "SELECT first_name, company FROM customer WHERE company IS NULL",
    "SELECT * FROM genre UNION ALL SELECT * FROM media_type",
])
def test_normal_results_give_no_warning(check, sql):
    assert check(sql) == []


REPEATED = "may use rows of invoice more than once, because invoice_line"
GENRES = f"{LINES} JOIN track t ON t.track_id = il.track_id JOIN genre g ON g.genre_id = t.genre_id"


@pytest.mark.parametrize("sql, expected", [
    # Question 7 of the verified queries, with a join that repeats each order.
    (f"SELECT i.billing_country, ROUND(AVG(i.total), 2) AS average_order_value {LINES} GROUP BY 1", REPEATED),
    (f"SELECT SUM(i.total) AS revenue {LINES}", REPEATED),
    (f"SELECT i.billing_country, SUM(total) AS revenue {LINES} GROUP BY 1", REPEATED),
    (f"SELECT g.name, SUM(i.total) AS revenue {GENRES} GROUP BY g.genre_id, g.name", REPEATED[:43]),
    (f"SELECT COUNT(i.invoice_id) AS orders {LINES}", REPEATED),
    ("SELECT SUM(i.total) AS revenue FROM invoice i, invoice_line il WHERE il.invoice_id = i.invoice_id", REPEATED),
    ("SELECT SUM(total) AS revenue FROM invoice LEFT JOIN invoice_line USING (invoice_id)", REPEATED),
    (f"SELECT SUM(CASE WHEN il.quantity > 0 THEN i.total END) AS revenue {LINES}", REPEATED),
    (f"SELECT i.billing_country {LINES} GROUP BY 1 HAVING AVG(i.total) > 5", REPEATED),
    # Two tables with many rows each: COUNT(*) counts every pair.
    ("SELECT COUNT(*) AS n FROM track t JOIN invoice_line il ON il.track_id = t.track_id "
     "JOIN playlist_track pt ON pt.track_id = t.track_id", "COUNT may use rows more than once"),
    # In a WITH query, in a subquery, and repeated inside one but added up outside it.
    (f"WITH c AS (SELECT i.billing_country, AVG(i.total) AS v {LINES} GROUP BY 1) SELECT MAX(v) AS v FROM c", REPEATED),
    (f"SELECT name FROM genre WHERE genre_id < (SELECT AVG(i.total) {LINES})", REPEATED),
    (f"WITH x AS (SELECT i.billing_country, i.total {LINES}) SELECT AVG(total) AS v FROM x", REPEATED),
    ("WITH il AS (SELECT invoice_id FROM invoice_line) "
     "SELECT AVG(i.total) AS v FROM invoice i JOIN il ON il.invoice_id = i.invoice_id",
     "may use rows of invoice more than once, because il "),
])
def test_repeated_rows_give_one_warning(check, sql, expected):
    [warning] = check(sql)
    assert expected in warning


@pytest.mark.parametrize("sql", [
    # Added up to one row per order before the join
    "WITH l AS (SELECT invoice_id, SUM(quantity) AS n FROM invoice_line GROUP BY invoice_id) "
    "SELECT AVG(i.total) AS v FROM invoice i JOIN l ON l.invoice_id = i.invoice_id",
    "SELECT AVG(i.total) AS v FROM invoice i JOIN (SELECT DISTINCT invoice_id FROM invoice_line) l USING (invoice_id)",
    f"SELECT AVG(total) AS v FROM (SELECT DISTINCT i.invoice_id, i.total {LINES}) o",
    "WITH g AS (SELECT g.genre_id, g.name, COUNT(*) AS n FROM genre g JOIN track t ON t.genre_id = g.genre_id "
    "GROUP BY g.genre_id, g.name) SELECT AVG(t.milliseconds) AS v FROM track t JOIN g ON g.genre_id = t.genre_id",
    "SELECT AVG(total) AS v FROM invoice WHERE invoice_id IN (SELECT invoice_id FROM invoice_line)",
    # The condition is about genre, but the rows that count are order lines
    f"SELECT 100.0 * SUM(CASE WHEN g.name = 'Rock' THEN 1 ELSE 0 END) / COUNT(*) AS rock_percentage {GENRES}",
    "SELECT i.invoice_id, (SELECT SUM(il.quantity) FROM invoice_line il WHERE il.invoice_id = i.invoice_id) AS n "
    "FROM invoice i",
    "SELECT AVG(i.total) AS v FROM invoice i CROSS JOIN (SELECT MAX(quantity) AS q FROM invoice_line) m",
    "SELECT SUM(COUNT(*)) OVER () AS n FROM invoice GROUP BY billing_country",
    "SELECT m.month, SUM(i.total) AS revenue FROM generate_series(1, 12) AS m(month) "
    "JOIN invoice i ON EXTRACT(MONTH FROM i.invoice_date) = m.month GROUP BY m.month",
])
def test_rows_used_once_give_no_warning(check, sql):
    assert check(sql) == []


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="Known limit, listed in the README")
@pytest.mark.parametrize("sql", [
    pytest.param("SELECT SUM(total) AS revenue FROM invoice WHERE invoice_date >= '2019-01-01' "
                 "AND invoice_date < '2022-01-01'", id="date range partly covered"),
    pytest.param("SELECT name FROM artist WHERE artist_id = -1", id="empty result"),
    pytest.param(f"SELECT COUNT(*) AS orders {LINES}", id="COUNT(*) of lines when orders were meant"),
])
def test_known_limits(check, sql):
    warnings = check(sql)
    if warnings is None:
        pytest.fail("the checks broke")  # not an AssertionError, so this is not an expected miss
    assert warnings


def test_is_not_null_does_not_skip_the_null_check(check):
    assert check("SELECT company FROM customer WHERE city IS NOT NULL") == ["83% of the values in company are empty."]


def answer(monkeypatch, sql):
    monkeypatch.setattr(pipeline, "generate_sql", lambda system, question: SQLReply(
        answerable=True, interpretations=[], sql=sql, explanation="Why", confidence=0.9, tables=[], columns=[]))
    return pipeline.answer("How much did we sell in 2030?")


def test_pipeline_warns_and_still_shows_the_result(monkeypatch):
    result = answer(monkeypatch, "SELECT COUNT(*) AS n FROM invoice WHERE invoice_date >= '2030-01-01'")
    assert len(result.data) == 1 and "No invoice_date matches" in result.warnings[0]


def test_pipeline_still_answers_when_the_checks_fail(monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("broken")
    monkeypatch.setattr(sanity, "qualify", fail)
    result = answer(monkeypatch, "SELECT 1 AS n")
    assert result.warnings is None and len(result.data) == 1
