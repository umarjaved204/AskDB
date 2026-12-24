"""Daily cap on questions, to protect the free LLM quota."""
import logging
from datetime import UTC, datetime
from threading import Lock

from askdb.config import LOG_DIR, MAX_QUESTIONS_PER_DAY

log = logging.getLogger(__name__)
_lock = Lock()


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
