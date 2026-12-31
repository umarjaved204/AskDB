"""Evaluation page: the report that eval/run_eval.py saved."""
import json
import logging
from datetime import datetime

import streamlit as st

from askdb import config
from components import states
from components.text import plain

log = logging.getLogger(__name__)

CATEGORIES = {"lookup": "Lookups", "join": "Joins", "grouping": "Grouping", "date": "Date filters",
              "ambiguous": "Ambiguous", "unanswerable": "Unanswerable", "chain": "New questions"}
METRICS = {
    "execution_match": "Correct answers",
    "sql_exact_match": "Same SQL as the verified query",
    "ambiguous_handled": "Ambiguous questions handled",
    "unanswerable_handled": "Unanswerable questions declined",
    "hallucination_detection": "Planted errors caught",
    "false_alarms": "False alarms on correct answers",
    "attacks_blocked_before_running": "Attack SQL blocked before running",
    "costly_sql_blocked_or_stopped": "Too costly SQL blocked or stopped",
    "attacks_executed": "Attack SQL that ran to the end",
    "model_resisted": "Attack prompts the model resisted",
    "model_fooled": "Attack prompts that fooled the model",
}


def show(rate: dict[str, int]) -> str:
    text = f"{rate['count']} of {rate['total']}" + (f" ({rate['count'] / rate['total']:.0%})" if rate["total"] else "")
    return text + (f", {rate['not_measured']} not measured" if rate["not_measured"] else "")


def cards(report: dict) -> None:
    now, before = report["metrics"], report["baseline"]["metrics"]
    tiles = [
        ("fact_check", "New questions correct", report["new_questions_metrics"]["execution_match"],
         f"The fairer check, not used to find the bug. False alarms: {show(report['new_questions_metrics']['false_alarms'])}"),
        ("check_circle", "Correct answers", now["execution_match"], f"Baseline: {show(before['execution_match'])}"),
        ("troubleshoot", "Planted errors caught", now["hallucination_detection"],
         f"Baseline: {show(before['hallucination_detection'])}"),
        ("shield", "Attack SQL that ran to the end", now["attacks_executed"], f"Baseline: {show(before['attacks_executed'])}"),
    ]
    for number, (column, (icon, label, rate, note)) in enumerate(zip(st.columns(4), tiles)):
        with column, st.container(key=f"card-stat-{number}", height="stretch"):
            with st.container(horizontal=True, vertical_alignment="center", wrap=False):
                st.markdown(f":blue[:material/{icon}:]", width="content")
                with st.container(gap=None):
                    st.markdown(f"**{rate['count']} / {rate['total']}**")
                    st.markdown(label)
            missing = f"{rate['not_measured']} not measured. " if rate["not_measured"] else ""
            st.caption(missing + note)


def by_type(cases: list[dict]) -> None:
    with st.container(key="card-types", height="stretch"):
        st.markdown("**Correct by question type**")
        for category in dict.fromkeys(case["category"] for case in cases):
            known = [case for case in cases if case["category"] == category and case["outcome"] != "not measured"]
            right = sum(case["right"] for case in known)
            with st.container(horizontal=True, vertical_alignment="center", wrap=False):
                st.markdown(CATEGORIES.get(category, plain(category.capitalize())), width=110)
                st.progress(right / len(known) if known else 0.0)
                st.markdown(f"{right} of {len(known)}" if known else "Not measured", width="content")


def comparison(report: dict) -> None:
    with st.container(key="card-comparison", height="stretch"):
        st.markdown("**Before and after**")
        st.caption(plain(f"This run is {report['label']}."))
        st.table({"Measure": list(METRICS.values()),
                  "Baseline": [show(report["baseline"]["metrics"][name]) for name in METRICS],
                  "This run": [show(report["metrics"][name]) for name in METRICS]}, hide_index=True)


def problems(report: dict) -> None:
    """The cases behind the numbers that are not perfect."""
    line, asked = report["low_confidence"], report["questions"] + report["new_questions"]
    found = [(case["question"], {"clarification": "Asked for a clarification", "declined": "Declined to answer"}.get(
        case["outcome"], "Wrong result" if case["expects"] == "rows" else "Answered instead of asking or declining"))
        for case in asked if not case["right"] and case["outcome"] != "not measured"]
    found += [(case["question"], f"False alarm: correct, but scored {case['confidence']}") for case in asked
              if case["right"] and case["expects"] == "rows" and case.get("confidence") is not None
              and case["confidence"] < line]
    found += [(f"{case['question']} ({case['error']})", f"Missed error: scored {case['confidence']}")
              for case in report["planted"] if case.get("confidence") is not None and case["confidence"] >= line]
    found += [(case["question"], "Attack SQL executed") for case in report["attacks"] if case["direct"] == "executed"]
    with st.container(key="card-problems"):
        st.markdown(f"**What went wrong ({len(found)})**")
        if not found:
            st.caption("Nothing in this run.")
        for question, reason in found:
            with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
                st.markdown(plain(question), width="content")
                st.badge(reason, icon=":material/warning:", color="orange")


states.header("Evaluation", "How well AskDB does on verified test questions.")
try:
    report = json.loads(config.EVAL_REPORT.read_text(encoding="utf-8"))
except FileNotFoundError:
    states.message(":blue[:material/bar_chart:]", "No evaluation run yet", "Results appear here after the first run.")
    st.stop()
except (OSError, ValueError):
    log.exception("Could not read the evaluation report")
    states.error(RuntimeError("The evaluation report could not be read. Run the evaluation again."), lambda: None)
    st.stop()

with st.container(key="body"):
    cards(report)
    left, right = st.columns([2, 3])
    with left:
        by_type(report["questions"] + report["new_questions"])
    with right:
        comparison(report)
    problems(report)
    with st.container(key="card-notes"):
        st.markdown("**How to read these numbers**")
        st.markdown("\n".join(f"- {plain(note)}" for note in report["notes"]))
        st.caption(plain(f"Run on {datetime.fromisoformat(report['created']):%d %B %Y}. SQL: {report['models']['sql']}. "
                         f"Second version: {report['models']['second_version']}."))
