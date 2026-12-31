import pytest

from askdb import feedback, pipeline, ratelimit
from askdb.guardrails import audit
from askdb.llm import LLMError
from askdb.validation import backtranslate


@pytest.fixture(autouse=True)
def temporary_logs(monkeypatch, tmp_path):
    """Keep test queries out of the real logs and the real question counts."""
    monkeypatch.setattr(feedback, "FEEDBACK_LOG", tmp_path / "feedback.jsonl")
    monkeypatch.setattr(audit, "AUDIT_LOG", tmp_path / "queries.jsonl")
    monkeypatch.setattr(ratelimit, "LOG_DIR", tmp_path)
    monkeypatch.setattr(ratelimit, "_sessions", {})


@pytest.fixture(autouse=True)
def no_llm_cache(monkeypatch):
    """Off, even when the local .env switches it on."""
    monkeypatch.delenv("LLM_CACHE", raising=False)


@pytest.fixture(autouse=True)
def no_live_back_translation(monkeypatch):
    """Every answered question is checked by an LLM, so without this the pipeline tests would call it."""
    def unavailable(*args):
        raise LLMError("No LLM in tests")
    monkeypatch.setattr(backtranslate, "ask_llm", unavailable)


@pytest.fixture(autouse=True)
def no_second_version(monkeypatch):
    """Off, so that each pipeline test runs one query. test_multi_query.py switches it on."""
    monkeypatch.setattr(pipeline, "MULTI_QUERY", False)
