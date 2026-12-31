"""Session and daily caps on questions, to protect the free LLM quota."""
import logging
from datetime import UTC, datetime
from threading import Lock
from time import monotonic

from askdb.config import LOG_DIR, MAX_QUESTIONS_PER_DAY, MAX_QUESTIONS_PER_SESSION, SESSION_WINDOW_SECONDS

log = logging.getLogger(__name__)
_lock = Lock()
_sessions: dict[str, list[float]] = {}  # when each session asked its recent questions


def count_session_question(session_id: str) -> bool:
    """Count one question of this session. False when it already asked too many in the last minutes."""
    # shortcut: a page reload or a new id starts a new session, so only the daily cap is a hard limit.
    # Limit by login or address before any public hosting.
    global _sessions
    now = monotonic()
    with _lock:
        recent = {key: [time for time in times if now - time < SESSION_WINDOW_SECONDS]
                  for key, times in _sessions.items()}
        _sessions = {key: times for key, times in recent.items() if times}
        times = _sessions.setdefault(session_id, [])
        if len(times) >= MAX_QUESTIONS_PER_SESSION:
            return False
        times.append(now)
    return True


def count_question() -> bool:
    """Count one question. False when today's limit is already reached."""
    # A file, because the API and Streamlit are separate processes that share the quota. One byte per question.
    path = LOG_DIR / f"questions-{datetime.now(UTC):%Y-%m-%d}.count"
    try:
        # shortcut: the lock covers one process, so two at the same moment can pass the limit by one
        with _lock:
            LOG_DIR.mkdir(exist_ok=True)
            with open(path, "ab") as file:
                if file.tell() >= MAX_QUESTIONS_PER_DAY:
                    return False
                file.write(b".")
    except OSError:  # the free tiers cannot cost money, so a broken counter does not stop the app
        log.exception("Question could not be counted")
    return True
