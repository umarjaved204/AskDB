"""User marks on results: one JSON line for each click. eval/promote.py reads them for a manual review."""
import json
from datetime import UTC, datetime
from threading import Lock

from askdb.config import FEEDBACK_LOG

_lock = Lock()  # Streamlit answers several users from different threads


def save(run_id: str, **details) -> None:
    """Add a line for one run. The newest line of a run counts. Raises OSError when it cannot be written."""
    line = json.dumps({"time": datetime.now(UTC).isoformat(), "id": run_id, **details})
    # shortcut: the file grows without limit, rotate it before any public hosting
    with _lock:
        FEEDBACK_LOG.parent.mkdir(exist_ok=True)
        with open(FEEDBACK_LOG, "a", encoding="utf-8") as file:
            file.write(line + "\n")


def read_unreviewed() -> list[dict]:
    """The newest mark of each run that has not been reviewed since, oldest run first."""
    latest: dict[str, dict] = {}
    try:
        with open(FEEDBACK_LOG, encoding="utf-8") as file:
            for line in file:
                try:
                    entry = json.loads(line)
                except ValueError:  # a line that was only partly written
                    continue
                latest[entry["id"]] = entry
    except FileNotFoundError:
        pass
    return [entry for entry in latest.values() if not entry.get("reviewed")]
