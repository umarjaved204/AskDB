"""Guardrail card: one row per check."""
import streamlit as st

from askdb.config import MAX_NESTING, MAX_ROWS
from askdb.guardrails.report import CheckResult

LABELS = {
    "statement": "Single SELECT statement",
    "names": "Tables and columns exist",
    "functions": "No forbidden functions",
    "personal_columns": "Personal columns blocked",
    "nesting": f"At most {MAX_NESTING} nested queries",
    "row_limit": f"Row limit applied ({MAX_ROWS})",
    "scan": "Scan estimate OK",
    "read_only": "Read-only connection",
}


def guardrails(checks: list[CheckResult]) -> None:
    passed = sum(check.passed is True for check in checks)
    failed = any(check.passed is False for check in checks)
    with st.container(border=True, key="card-guardrails-failed" if failed else "card-guardrails", height="stretch"):
        with st.container(key="guard-head", gap=None):
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                icon = ":material/verified_user:" if failed else ":green[:material/verified_user:]"
                st.markdown(f"{icon}**Guardrail Inspection**", width="content")
                st.badge(f"{passed} / {len(checks)} passed", color="red" if failed else "green")
            if passed == len(checks):
                st.caption("All safety checks completed before execution.")
        with st.container(key="checks", gap=None):
            for check in checks:
                if check.passed is None:  # never a green check for something that was not checked
                    icon, status = ":gray[:material/remove:]", f":gray-badge[{check.reason.rstrip('.')}]"
                elif check.passed:
                    icon, status = ":green[:material/check:]", ":green-badge[Passed]"
                else:
                    icon, status = ":red[:material/close:]", ":red-badge[Failed]"
                with st.container(horizontal=True, horizontal_alignment="distribute", wrap=False):
                    st.markdown(f"{icon}{LABELS[check.name]}", width="content")
                    st.markdown(status, width="content")
        if passed == len(checks):
            with st.container(key="safe"):
                st.markdown(":green[:material/check_circle: **Safe to execute**]", text_alignment="center")
