"""Scan limit: how many rows PostgreSQL expects to work through, from its EXPLAIN plan."""
from math import prod

from askdb.config import MAX_SCANNED_ROWS


def scanned_rows(plan: list[dict]) -> int:
    """Add up the estimated rows of every step in EXPLAIN (FORMAT JSON) output."""
    total, nodes = 0, [plan[0]["Plan"]]
    while nodes:
        node = nodes.pop()
        children = node.get("Plans", [])
        nodes += children
        if node["Node Type"] == "Nested Loop":  # compares every pair, however few it returns
            total += prod(child["Plan Rows"] for child in children[:2])
        else:
            total += node["Plan Rows"]
    return total


def check_scan(plan: list[dict], limit: int = MAX_SCANNED_ROWS) -> str | None:
    """Return why the SQL is blocked, or None. An estimate can be too low; the timeout covers that."""
    if scanned_rows(plan) > limit:
        return "The query would read too much data. Try a narrower question."
    return None
