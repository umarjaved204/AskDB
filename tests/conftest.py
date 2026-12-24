import pytest

from askdb.guardrails import audit


@pytest.fixture(autouse=True)
def temporary_audit_log(monkeypatch, tmp_path):
    """Keep test queries out of the real log."""
    monkeypatch.setattr(audit, "AUDIT_LOG", tmp_path / "queries.jsonl")
