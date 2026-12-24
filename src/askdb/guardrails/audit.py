"""Audit log: one JSON line for every query that ran, failed or was blocked. Server-side only."""
import json
import logging
from collections import deque
from datetime import UTC, datetime
from threading import Lock

from askdb.config import AUDIT_LOG, HISTORY_ENTRIES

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


def read_history(session_id: str) -> list[dict]:
    """The latest questions of one session, newest first. Entries of other sessions are never returned."""
    # shortcut: reads the whole file each time, index it when the log gets large
    entries: deque[dict] = deque(maxlen=HISTORY_ENTRIES)
    try:
        with open(AUDIT_LOG, encoding="utf-8") as file:
            for line in file:
                try:
                    entry = json.loads(line)
                except ValueError:  # a line that was only partly written
                    continue
                if entry.get("session_id") == session_id:
                    entries.append(entry)
    except FileNotFoundError:
        pass
    return list(reversed(entries))
