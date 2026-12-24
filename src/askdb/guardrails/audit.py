"""Audit log: one JSON line for every query that ran, failed or was blocked. Server-side only."""
import json
import logging
from datetime import UTC, datetime
from threading import Lock

from askdb.config import AUDIT_LOG

log = logging.getLogger(__name__)
_lock = Lock()  # Streamlit and FastAPI answer several users from different threads


def record(status: str, question: str, sql: str, **details) -> None:
    """Add a line. A failed write goes to the server log and never changes what happens to the query."""
    line = json.dumps({"time": datetime.now(UTC).isoformat(), "status": status,
                       "question": question, "sql": sql, **details})
    try:
        # shortcut: the file grows without limit, rotate it before any public hosting
        with _lock:
            AUDIT_LOG.parent.mkdir(exist_ok=True)
            with open(AUDIT_LOG, "a", encoding="utf-8") as file:
                file.write(line + "\n")
    except OSError:
        log.exception("Audit log could not be written: %s", line)
