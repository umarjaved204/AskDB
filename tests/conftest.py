import pytest

from askdb.guardrails import audit
from askdb.llm import LLMError
from askdb.validation import backtranslate


@pytest.fixture(autouse=True)
def temporary_audit_log(monkeypatch, tmp_path):
    """Keep test queries out of the real log."""
    monkeypatch.setattr(audit, "AUDIT_LOG", tmp_path / "queries.jsonl")


@pytest.fixture(autouse=True)
def no_live_back_translation(monkeypatch):
    """Every answered question is checked by an LLM, so without this the pipeline tests would call it."""
    def unavailable(*args):
        raise LLMError("No LLM in tests")
    monkeypatch.setattr(backtranslate, "ask_llm", unavailable)
