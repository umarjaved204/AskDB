"""Prompt and LLM tests. No network: a local server stands in for the providers."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
from pydantic import ValidationError

from askdb import llm
from askdb.config import HIDDEN_COLUMNS
from askdb.db import connect, run_sql
from askdb.generate import SQLReply, generate_sql
from askdb.llm import LLMError
from askdb.prompts import EXAMPLES, build_system_prompt
from askdb.schema import get_foreign_keys, get_sample_values, get_schema


def reply(sql):
    return {"answerable": True, "interpretations": [], "sql": sql, "explanation": "Why", "confidence": 0.9,
            "tables": [], "columns": []}


@pytest.fixture
def providers(monkeypatch):
    """A local server in place of both providers. It sends the queued replies; an int is an HTTP error."""
    queues, requests = {"groq": [], "gemini": []}, []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            name = "groq" if "chat/completions" in self.path else "gemini"
            requests.append((name, self.rfile.read(int(self.headers["Content-Length"])).decode()))
            args = queues[name].pop(0)
            if isinstance(args, int):
                status, body = args, {"error": {"message": "secret detail", "code": args}}
            elif name == "groq":
                call = {"id": "1", "type": "function",
                        "function": {"name": "SQLReply", "arguments": json.dumps(args)}}
                status, body = 200, {
                    "id": "1", "object": "chat.completion", "created": 0, "model": "m",
                    "choices": [{"index": 0, "finish_reason": "tool_calls",
                                 "message": {"role": "assistant", "content": None, "tool_calls": [call]}}],
                }
            else:
                part = {"functionCall": {"name": "SQLReply", "args": args}}
                status, body = 200, {"candidates": [
                    {"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}
                ]}
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("GROQ_BASE_URL", url)
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", url)
    monkeypatch.setenv("GROQ_API_KEY", "fake")
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    yield queues, requests
    server.shutdown()
    server.server_close()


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


BROKEN = reply("SELECT FROM WHERE (")


@pytest.mark.parametrize("groq, gemini, expected, calls", [
    ([reply("SELECT 1")], [], "SELECT 1", ["groq"]),
    ([BROKEN, reply("SELECT 1")], [], "SELECT 1", ["groq", "groq"]),
    ([429], [reply("SELECT 2")], "SELECT 2", ["groq", "gemini"]),
    ([BROKEN, BROKEN], [reply("SELECT 2")], "SELECT 2", ["groq", "groq", "gemini"]),
    ([429], [BROKEN, reply("SELECT 2")], "SELECT 2", ["groq", "gemini", "gemini"]),
])
def test_one_retry_for_bad_sql_then_gemini(providers, groq, gemini, expected, calls):
    queues, requests = providers
    queues.update(groq=groq, gemini=gemini)
    result = generate_sql("the system prompt", "the question")
    assert (result.sql, result.explanation, result.confidence) == (expected, "Why", 0.9)
    assert [name for name, _ in requests] == calls
    assert all("the system prompt" in body and "the question" in body for _, body in requests)
    assert all(json.loads(body).get("generationConfig", json.loads(body))["temperature"] == 0 for _, body in requests)


@pytest.mark.parametrize("first, second, calls", [
    ({"groq": [reply("SELECT 1")]}, {"gemini": [reply("SELECT 2")]}, ["groq", "gemini"]),
    ({"groq": [429], "gemini": [reply("SELECT 1")]}, {"groq": [reply("SELECT 2")]}, ["groq", "gemini", "groq"]),
])
def test_the_second_version_comes_from_the_other_provider(providers, first, second, calls):
    queues, requests = providers
    queues.update(first)
    provider = generate_sql("system", "question")._provider
    queues.update(second)
    assert generate_sql("system", "question", skip=provider).sql == "SELECT 2"
    assert [name for name, _ in requests] == calls


def test_cache_reuses_replies_per_provider(monkeypatch, tmp_path, providers):
    monkeypatch.setenv("LLM_CACHE", "1")
    monkeypatch.setattr(llm, "LLM_CACHE_DIR", tmp_path / "cache")
    queues, requests = providers
    queues.update(groq=[reply("SELECT 1"), reply("SELECT 3")], gemini=[reply("SELECT 2")])
    for _ in range(2):
        first = generate_sql("system", "question")
        assert (first.sql, first._provider) == ("SELECT 1", "ask_groq")
        assert generate_sql("system", "question", skip="ask_groq").sql == "SELECT 2"
    assert [name for name, _ in requests] == ["groq", "gemini"]
    for file in (tmp_path / "cache").iterdir():
        file.write_text("damaged")
    assert generate_sql("system", "question").sql == "SELECT 3"


def test_error_hides_details_when_both_fail(providers):
    providers[0].update(groq=[429], gemini=[400])
    with pytest.raises(LLMError) as error:
        generate_sql("system", "question")
    assert "secret detail" not in str(error.value)


@pytest.mark.parametrize("change", [
    {"sql": "I cannot answer: that is not in the data"},
    {"sql": "```sql\nSELECT 1\n```"},
    {"sql": " "},
    {"confidence": 1.5},
])
def test_bad_replies_are_rejected(change):
    with pytest.raises(ValidationError):
        SQLReply(**reply("SELECT 1") | change)
