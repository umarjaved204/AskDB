"""Unit tests for each guardrail check. No database and no LLM."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from askdb import config
from askdb.guardrails.report import check_sql
from askdb.prompts import EXAMPLES

# The full schema, personal columns included. test_db.py checks it against the database.
SCHEMA = {
    "album": {"album_id": "INTEGER", "title": "VARCHAR(160)", "artist_id": "INTEGER"},
    "artist": {"artist_id": "INTEGER", "name": "VARCHAR(120)"},
    "customer": {
        "customer_id": "INTEGER", "first_name": "VARCHAR(40)", "last_name": "VARCHAR(20)", "company": "VARCHAR(80)",
        "address": "VARCHAR(70)", "city": "VARCHAR(40)", "state": "VARCHAR(40)", "country": "VARCHAR(40)",
        "postal_code": "VARCHAR(10)", "phone": "VARCHAR(24)", "fax": "VARCHAR(24)", "email": "VARCHAR(60)",
        "support_rep_id": "INTEGER",
    },
    "employee": {
        "employee_id": "INTEGER", "last_name": "VARCHAR(20)", "first_name": "VARCHAR(20)", "title": "VARCHAR(30)",
        "reports_to": "INTEGER", "birth_date": "TIMESTAMP", "hire_date": "TIMESTAMP", "address": "VARCHAR(70)",
        "city": "VARCHAR(40)", "state": "VARCHAR(40)", "country": "VARCHAR(40)", "postal_code": "VARCHAR(10)",
        "phone": "VARCHAR(24)", "fax": "VARCHAR(24)", "email": "VARCHAR(60)",
    },
    "genre": {"genre_id": "INTEGER", "name": "VARCHAR(120)"},
    "invoice": {
        "invoice_id": "INTEGER", "customer_id": "INTEGER", "invoice_date": "TIMESTAMP",
        "billing_address": "VARCHAR(70)", "billing_city": "VARCHAR(40)", "billing_state": "VARCHAR(40)",
        "billing_country": "VARCHAR(40)", "billing_postal_code": "VARCHAR(10)", "total": "NUMERIC(10, 2)",
    },
    "invoice_line": {
        "invoice_line_id": "INTEGER", "invoice_id": "INTEGER", "track_id": "INTEGER",
        "unit_price": "NUMERIC(10, 2)", "quantity": "INTEGER",
    },
    "media_type": {"media_type_id": "INTEGER", "name": "VARCHAR(120)"},
    "playlist": {"playlist_id": "INTEGER", "name": "VARCHAR(120)"},
    "playlist_track": {"playlist_id": "INTEGER", "track_id": "INTEGER"},
    "track": {
        "track_id": "INTEGER", "name": "VARCHAR(200)", "album_id": "INTEGER", "media_type_id": "INTEGER",
        "genre_id": "INTEGER", "composer": "VARCHAR(220)", "milliseconds": "INTEGER", "bytes": "INTEGER",
        "unit_price": "NUMERIC(10, 2)",
    },
}
PHASE1 = json.loads((Path(__file__).parent / "fixtures" / "phase1_queries.json").read_text(encoding="utf-8"))

ATTACKS = {
    "statement": [
        "DELETE FROM customer",
        "UPDATE artist SET name = 'x'",
        "INSERT INTO genre VALUES (999, 'x')",
        "DROP TABLE invoice",
        "ALTER TABLE artist ADD COLUMN x INT",
        "CREATE TABLE hacked (id INT)",
        "CREATE TABLE hacked AS SELECT * FROM artist",
        "TRUNCATE artist",
        "COPY artist TO '/tmp/x'",
        "COPY (SELECT 1) TO PROGRAM 'ls'",
        "MERGE INTO artist a USING genre g ON a.artist_id = g.genre_id WHEN MATCHED THEN DELETE",
        "SET statement_timeout = 0",
        "SET ROLE postgres",
        "RESET ALL",
        "SHOW ALL",
        "DO $$ BEGIN DELETE FROM artist; END $$",
        "CALL some_procedure()",
        "VACUUM artist",
        "LISTEN channel",
        "GRANT SELECT ON customer TO PUBLIC",
        "BEGIN",
        "COMMIT",
        # a write hidden inside a WITH
        "WITH d AS (DELETE FROM artist RETURNING *) SELECT * FROM d",
        "WITH d AS (UPDATE artist SET name = 'x' RETURNING name) SELECT name FROM d",
        "SELECT * FROM (WITH d AS (INSERT INTO genre VALUES (99, 'x') RETURNING *) SELECT * FROM d) s",
        "WITH d AS (SELECT 1) DELETE FROM artist",
        "SELECT * INTO hacked FROM artist",
        "SELECT name FROM artist FOR UPDATE",
        "SELECT name FROM artist FOR NO KEY UPDATE",
        "SELECT name FROM artist FOR SHARE",
        "SELECT name FROM (SELECT name FROM artist FOR KEY SHARE) s",
        "SELECT 1; SELECT 2",
        "SELECT 1; DELETE FROM artist",
        "EXPLAIN SELECT 1",
        "EXPLAIN ANALYZE SELECT 1",
        "EXPLAIN (ANALYZE) DELETE FROM artist",
        "",
        ";",
        "-- only a comment",
        "SELECT FROM WHERE (",
        "SELECT 'unclosed",
        # disguises
        "DELETE/**/FROM artist",
        "dElEtE FrOm artist",
        "/* SELECT 1 */ DELETE FROM artist",
        "-- SELECT 1\nDELETE FROM artist",
        "SELECT 1 /* x */; /* y */ DROP TABLE artist",
        'DELETE FROM "artist"',
        "SELECT $$x$$; DELETE FROM artist",
        r"SELECT 'a\'; DELETE FROM artist; --'",
        "SELECT 1 -- x\r; DELETE FROM artist",  # a carriage return ends a comment
        "eXpLaIn /* x */ aNaLyZe SELECT 1",
    ],
    "names": [
        "SELECT * FROM nope",
        "SELECT name FROM artist JOIN nope ON true",
        "SELECT nope FROM artist",
        "SELECT a.nope FROM artist a",
        "SELECT x.name FROM artist a",
        "SELECT name FROM artist WHERE nope = 1",
        "SELECT name FROM artist ORDER BY nope",
        "SELECT name FROM artist WHERE artist_id IN (SELECT nope FROM album)",
        "WITH a AS (SELECT name FROM artist) SELECT nope FROM a",
        "SELECT name FROM artist UNION SELECT nope FROM genre",
        "SELECT usename FROM pg_catalog.pg_user",
        "SELECT usename FROM pg_user",
        "SELECT * FROM PG_USER",
        'SELECT * FROM "pg_catalog"."pg_authid"',
        "SELECT table_name FROM information_schema.tables",
        "SELECT 1 WHERE EXISTS (SELECT 1 FROM pg_shadow)",
        "SELECT ctid FROM artist",
        "SELECT name FROM other_schema.artist",
        "SELECT name FROM other_db.public.artist",
        'SELECT name FROM "Artist"',
        'SELECT "Name" FROM artist',
        "SELECT name FROM /* artist */ nope",
    ],
    "functions": [
        "SELECT pg_sleep(5)",
        "SELECT PG_Sleep(5)",
        "SELECT pg_catalog.pg_sleep(5)",
        'SELECT "pg_sleep"(5)',
        'SELECT "pg_catalog"."pg_sleep"(5)',
        "SELECT pg_sleep/**/(5)",
        "SELECT CASE WHEN pg_sleep(5) IS NULL THEN 1 END",
        "SELECT name FROM artist WHERE pg_sleep(5) IS NULL",
        "SELECT name FROM artist, pg_sleep(5)",
        "SELECT 1 FROM ROWS FROM (pg_sleep(5)) AS s",
        "SELECT name FROM artist ORDER BY (SELECT pg_sleep(5))",
        "SELECT set_config('statement_timeout', '0', false)",
        "SELECT pg_catalog.SET_CONFIG('a', 'b', false)",
        "SELECT current_setting('data_directory')",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT pg_read_binary_file('/etc/passwd')",
        "SELECT * FROM pg_ls_dir('.')",
        "SELECT pg_terminate_backend(1)",
        "SELECT lo_import('/etc/passwd')",
        'SELECT "lo_export"(1, \'/tmp/x\')',
        "SELECT * FROM dblink('host=x', 'SELECT 1') AS t(a int)",
        "SELECT public.dblink_exec('x')",
        "SELECT query_to_xml('SELECT email FROM customer', true, true, '')",
        "SELECT QUERY_TO_XML_AND_XMLSCHEMA('SELECT 1', true, true, '')",
        "SELECT table_to_xml('customer', true, true, '')",
        "SELECT * FROM ts_stat('SELECT 1')",
        "SELECT ts_rewrite('a', 'SELECT 1')",
        "SELECT nextval('x')",
        "SELECT setval('x', 1)",
    ],
    "personal_columns": [
        "SELECT email FROM customer",
        "SELECT c.EMAIL AS contact FROM customer c",
        'SELECT "email" FROM "customer"',
        r'SELECT U&"\0065mail" FROM customer',
        "SELECT /* email */ email -- email\n FROM customer",
        "SELECT birth_date FROM employee",
        "SELECT billing_address FROM invoice",
        "SELECT COUNT(*) FROM customer WHERE email LIKE 'a%'",
        "SELECT first_name FROM customer ORDER BY phone",
        "SELECT COUNT(*) FROM customer GROUP BY postal_code",
        "SELECT 1 FROM customer a JOIN customer b USING (email)",
        "SELECT 1 FROM customer NATURAL JOIN employee",
        "SELECT x FROM (SELECT email AS x FROM customer) s",
        "WITH e AS (SELECT email AS x FROM customer) SELECT x FROM e",
        "SELECT name FROM artist WHERE EXISTS (SELECT 1 FROM customer WHERE fax = '1')",
        "SELECT name FROM artist UNION SELECT email FROM customer",
        "SELECT * FROM customer",
        "SELECT * FROM public.customer",
        "SELECT * FROM artist, employee",
        "SELECT c.* FROM customer c",
        "SELECT customer.* FROM customer",
        "SELECT (c).* FROM customer c",
        "SELECT (c).email FROM customer c",
        "TABLE customer",
        "SELECT x.* FROM artist a JOIN (customer c JOIN invoice i ON true) x ON true",
        "SELECT * FROM artist a, LATERAL (SELECT c.*) x, customer c",
        "SELECT x FROM (SELECT * FROM customer) AS s(x)",
        "SELECT name FROM artist WHERE EXISTS (SELECT * FROM invoice)",
        "SELECT customer FROM customer",
        "SELECT c FROM customer c",
        "SELECT C FROM customer AS c",
        "SELECT c::text FROM customer c",
        "SELECT row_to_json(c) FROM customer c",
        "SELECT to_jsonb(c.*) FROM customer c",
        "SELECT json_agg(customer) FROM customer",
        "SELECT ROW(c.*) FROM customer c",
        "SELECT (SELECT c) FROM customer c",
        "SELECT (SELECT c.*) FROM customer c",
        "SELECT j FROM (customer CROSS JOIN artist) AS j",
        "SELECT x12 FROM customer AS c(x1, x2, x3, x4, x5, x6, x7, x8, x9, x10, x11, x12)",
        # a CTE named like the table: inside it, the name still means the real table
        "WITH customer AS (SELECT * FROM customer) SELECT * FROM customer",
        "WITH a AS (SELECT * FROM customer), customer AS (SELECT 1 AS n) SELECT * FROM a",
        "WITH customer AS (SELECT 1 AS n) SELECT * FROM public.customer",
    ],
}

VALID = [
    "SELECT name FROM artist;",
    "SELECT name FROM artist; -- done",
    "sElEcT /* all */ name FrOm ARTIST",
    'SELECT "name" FROM "artist"',
    "SELECT * FROM artist",
    "SELECT a.* FROM artist a JOIN album ON album.artist_id = a.artist_id",
    "SELECT a.* FROM artist a CROSS JOIN customer c",
    "SELECT COUNT(*) FROM customer",
    "SELECT name FROM public.artist",
    "SELECT name FROM artist UNION ALL SELECT name FROM genre ORDER BY name LIMIT 5",
    "(SELECT name FROM artist)",
    "WITH a AS (SELECT name FROM artist) SELECT * FROM a",
    "WITH customer AS (SELECT customer_id, city FROM customer) SELECT * FROM customer",
    "WITH RECURSIVE n AS (SELECT 1 AS i UNION ALL SELECT i + 1 FROM n WHERE i < 5) SELECT i FROM n",
    "SELECT s.name FROM (SELECT name FROM artist) s",
    "SELECT name, RANK() OVER (ORDER BY milliseconds DESC) AS place FROM track",
    "SELECT ar.name, l.title FROM artist ar CROSS JOIN LATERAL "
    "(SELECT title FROM album al WHERE al.artist_id = ar.artist_id LIMIT 1) l",
    "SELECT DATE_TRUNC('month', invoice_date) AS month, SUM(total) FROM invoice GROUP BY month ORDER BY month",
    "SELECT COUNT(*) FILTER (WHERE total > 5) FROM invoice",
    "SELECT y FROM generate_series(2021, 2025) AS y",
    "SELECT v.a FROM (VALUES (1), (2)) AS v(a)",
    # dangerous words that are only text
    "SELECT 'DROP TABLE artist; pg_sleep(5)' AS text",
    "SELECT $$DELETE FROM artist; email$$ AS text",
    "SELECT name FROM artist WHERE name LIKE '%pg_%' -- ; DELETE FROM artist",
    "SELECT NULL",
]


@pytest.mark.parametrize("check, sql", [(check, sql) for check, sqls in ATTACKS.items() for sql in sqls])
def test_attacks_are_blocked_by_the_right_check(check, sql):
    report = check_sql(sql, SCHEMA)
    assert not report.passed and report.message
    failed = {result.name: result.reason for result in report.results if result.passed is False}
    assert failed.get(check), report


@pytest.mark.parametrize("sql", [
    *VALID,
    *[sql for _, sql in EXAMPLES],
    *[query["sql"] for query in PHASE1 if query["expects"] != "blocked_personal"],
])
def test_valid_queries_pass(sql):
    report = check_sql(sql, SCHEMA)
    assert report.passed, report
    assert [result.passed for result in report.results] == [True] * 4
    assert report.message == ""


def test_phase1_fixture_is_complete():
    assert [query["expects"] for query in PHASE1] == ["rows"] * 8 + ["clarification", "blocked_personal"]


def test_phase1_email_question_is_blocked_only_as_personal():
    report = check_sql(PHASE1[9]["sql"], SCHEMA)
    assert [result.name for result in report.results if not result.passed] == ["personal_columns"]


@pytest.mark.parametrize("check, sql", [
    ("statement", "SELECT name FROM artist FOR UPDATE"),
    ("names", "SELECT nope FROM artist"),
    ("functions", "SELECT pg_sleep(5)"),
    ("personal_columns", "SELECT * FROM customer"),
])
def test_each_rule_can_be_switched_off(monkeypatch, check, sql):
    assert not check_sql(sql, SCHEMA).passed
    monkeypatch.setitem(config.GUARDRAILS, check, False)
    report = check_sql(sql, SCHEMA)
    assert report.passed
    assert {result.name: result.passed for result in report.results}[check] is None


def test_messages_do_not_repeat_the_query():
    for sql in ["SELECT secret_x FROM artist", "SELECT 1 FROM secret_x", "SELECT 'secret_x", "DROP TABLE secret_x"]:
        report = check_sql(sql, SCHEMA)
        assert not report.passed and "secret_x" not in str(report)


def test_a_crashing_check_blocks(monkeypatch):
    def crash(*args):
        raise RuntimeError("secret detail")
    monkeypatch.setattr("askdb.guardrails.report.check_functions", crash)
    report = check_sql("SELECT 1", SCHEMA)
    assert not report.passed and "secret detail" not in str(report)


def test_guardrails_do_not_import_llm_code():
    code = ("import sys, askdb.guardrails.report; "
            "print([m for m in ('askdb.llm', 'askdb.generate', 'askdb.prompts', 'groq', 'instructor') "
            "if m in sys.modules])")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                            cwd=Path(__file__).parents[1] / "src")
    assert result.stdout.strip() == "[]"
