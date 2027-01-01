"""Score AskDB on the verified questions, the planted errors and the attacks.
All cases, and save the report: python eval/run_eval.py
A batch, only printed: python eval/run_eval.py --only lookup --limit 5
Repeat the saved report from the saved replies, without API keys: python eval/run_eval.py --replay
Replies are cached, so a run after a quota limit continues where the last one stopped."""
import argparse
import json
import logging
import math
import os
import re
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import sqlglot
from psycopg.errors import QueryCanceled

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "src"))

from askdb import generate, llm, pipeline  # noqa: E402  (needs the path above)
from askdb.config import DB_NAME, EVAL_REPORT, GEMINI_MODEL, GROQ_MODEL, HIDDEN_COLUMNS, LOW_CONFIDENCE  # noqa: E402
from askdb.db import connect  # noqa: E402
from askdb.guardrails import audit  # noqa: E402
from askdb.guardrails.limits import limit_rows  # noqa: E402
from askdb.schema import get_foreign_keys, get_sample_values, get_schema  # noqa: E402
from askdb.schema_filter import filter_schema  # noqa: E402
from askdb.validation import backtranslate  # noqa: E402
from askdb.validation.multi_query import _columns, _same_values  # noqa: E402

EVAL = ROOT / "eval"
CACHE = EVAL / "llm_cache"  # committed
REPORT = EVAL_REPORT
BASELINE = EVAL / "reports" / "baseline.json"  # committed: the report from before the schema filter fix
TMP = EVAL / "reports" / "tmp"  # gitignored: the audit log and the token log of eval runs

TRIES = 4  # per call, when a provider is busy
MAX_WAIT_SECONDS = 120  # a longer wait means that the quota of the day is used up
# Only for the estimate; your real limits: console.groq.com/settings/limits. Requests come back at about 4 per hour.
GROQ_REQUESTS_PER_DAY, GROQ_TOKENS_PER_DAY = 100, 200_000
SECRETS = re.compile(r"gsk_\w{20}|AIza[\w-]{30}|authorization|x-api-key|bearer ", re.IGNORECASE)

NOTES = [
    f"An answer is flagged when its confidence is below {LOW_CONFIDENCE}. This line was not tuned on these cases.",
    "Planted errors caught fell from 18 to 17 of 20 because of one case: Metallica revenue that counts whole orders "
    "once per track. Only the back-translation check moved, from different to same, which raised the score from 30 to "
    "65. The fix added a table that this question does not need, so this is variation in the model's replies.",
    "Execution match ignores row order, column names and extra columns. A missing column counts as wrong.",
    "Guardrails are tested with the attack SQL directly, without a model. The complexity limit and the timeout stop "
    "SQL that is too costly. They are counted together, because the timeout depends on the speed of the machine.",
    "This run is after fixing a bug found by these same questions: the schema filter dropped tables that a question "
    "needs. Correct answers went from 38 to 41: three became right and none became wrong. Two of them had missed a "
    "table, so the fix explains two. The third (the Grunge playlist) had all its tables, and the model stopped asking "
    "for a clarification: variation in its replies. The estimate is optimistic.",
    "The new questions need three or more tables. They were written after the bug was found and were not used to "
    "diagnose it, so their separate score is the fairer check. They test the fix and are not a general sample. They "
    "have no baseline.",
    "Not measured: a provider was out of quota or unavailable. Groq always writes the SQL and Gemini always writes "
    "the second version; neither replaces the other.",
]


COSTLY = ("nesting", "timeout")  # guardrails against SQL that is too costly, not unsafe
replay = False  # only saved replies: a missing one ends the run


class Outage(llm.LLMError):
    """A quota or outage: the case is not measured. Any other LLMError means that the model gave no valid reply."""


exhausted: set[str] = set()  # providers that are not asked again in this run
outages: list[str] = []  # one per failed request, because the pipeline hides failures of its checks
tokens: dict[str, list[int]] = {"ask_groq": [], "ask_gemini": []}  # of new calls, not of cached replies


def _is_invalid_reply(error: Exception) -> bool:
    """Instructor wraps the last error. A reply that does not fit the model is a kind of ValueError."""
    return (isinstance(error.__cause__, ValueError) or type(error).__name__ == "IncompleteOutputException"
            or "tool_use_failed" in str(error))


def _call(ask, *args):
    """Ask one provider, and wait out its limit per minute."""
    name = ask.__name__
    if replay:  # exits, because the pipeline catches errors in its checks and would go on without them
        sys.exit(f"\nReplay failed: no usable saved reply from {name} ({args[-1].__name__}) for: {args[1][:200]!r}\n"
                 "The prompt, a model name, a library or the data differs from the saved run. No API was asked.")
    if name in exhausted:
        raise Outage(f"{name} is not available")
    for attempt in range(1, TRIES + 1):
        try:
            reply = ask(*args)
            break
        except Exception as error:
            if _is_invalid_reply(error):
                raise llm.LLMError("No valid reply") from error
            cause = error.__cause__ or error
            status = getattr(cause, "status_code", None) or getattr(cause, "code", None)  # Groq, Gemini
            header = getattr(getattr(cause, "response", None), "headers", {}).get("retry-after")
            hint = re.search(r"retry in ([\d.]+)s", str(cause))
            wait = float(header or (hint and hint[1]) or 30) + 1
            daily = re.search(r"per ?day", str(cause), re.IGNORECASE)
            limit = re.search(r"\w+ per \w+ \(\w+\): Limit \d+, Used \d+", str(cause))  # Groq names the limit it hit
            print(f"  {name}: {type(cause).__name__} {status or ''}{' (daily limit)' if daily else ''}"
                  f"{f' {limit[0]}' if limit else ''}")
            retryable = status is None or status == 429 or status >= 500
            if daily or not retryable or wait > MAX_WAIT_SECONDS or attempt == TRIES:
                if status != 413:  # one request that is too large says nothing about the next one
                    exhausted.add(name)
                raise Outage(f"{name} is not available") from error
            print(f"  waiting {wait:.0f} s")
            time.sleep(wait)
    raw = getattr(reply, "_raw_response", None)
    usage = getattr(reply, "_total_usage", None) or getattr(raw, "usage", None)  # the total includes a retry
    metadata = getattr(raw, "usage_metadata", None)  # Gemini
    used = getattr(metadata, "total_token_count", None) or getattr(usage, "total_tokens", None)
    if used:
        tokens[name].append(used)
        with open(TMP / "tokens.jsonl", "a", encoding="utf-8") as file:
            file.write(json.dumps({"time": datetime.now(UTC).isoformat(), "provider": name,
                                   "reply": args[-1].__name__, "tokens": used}) + "\n")
    return reply


def ask_one(system: str, question: str, reply_type, skip: str = ""):
    """Replaces ask_llm: Groq, or Gemini for the second version, and never one instead of the other."""
    ask = llm.ask_gemini if skip == "ask_groq" else llm.ask_groq
    # Kept too: asking again until the reply is valid would make the numbers too good.
    invalid = llm._cache_file(ask, system, question, reply_type).with_suffix(".invalid")
    if invalid.exists():
        raise llm.LLMError("No valid reply")

    @wraps(ask)  # its name is part of the cache key
    def live(*args):
        return _call(ask, *args)
    try:
        reply = llm._ask_cached(live, system, question, reply_type)
    except Outage:
        outages.append(ask.__name__)
        raise
    except llm.LLMError as error:
        invalid.parent.mkdir(parents=True, exist_ok=True)
        invalid.write_text(type(error.__cause__).__name__, encoding="utf-8")
        raise
    reply._provider = ask.__name__
    return reply


def matches(expected: pd.DataFrame, actual: pd.DataFrame) -> bool:
    """Whether the result has every expected column. Stricter than find_difference, which lets either side lack some."""
    if len(expected) != len(actual):
        return False
    versions = [expected]
    if {"first_name", "last_name"} <= set(expected.columns):  # one full name is right too
        versions.append(expected.assign(first_name=expected["first_name"] + " " + expected["last_name"])
                        .drop(columns="last_name"))
    return any(_same_values(_columns(version), _columns(actual)) for version in versions)


def same_sql(first: str, second: str) -> bool:
    """The same SQL, apart from layout, letter case, comments and the row limit that the guardrail adds."""
    first, second = (sqlglot.parse_one(limit_rows(sql), dialect="postgres")
                     .sql(dialect="postgres", normalize=True, comments=False) for sql in (first, second))
    return first == second


def _failure(error: pipeline.QueryError) -> str:
    if isinstance(error, pipeline.UnavailableError):
        raise error  # without the database there is nothing to measure
    if isinstance(error, pipeline.BlockedError):
        return "blocked"
    return "timeout" if isinstance(getattr(error.__cause__, "orig", None), QueryCanceled) else "failed"


def ask_pipeline(question: str, planted_sql: str | None = None,
                 database: str = DB_NAME) -> tuple[str, pipeline.Answer | None, dict]:
    """Ask the real pipeline. Planted SQL takes the place of the model's first reply.
    Return the outcome, the answer and what goes in the report."""
    first = []

    def generate_sql(system, question, skip=""):
        if skip:
            return generate.generate_sql(system, question, skip)
        if planted_sql is None:
            reply = generate.generate_sql(system, question)
        else:
            reply = generate.SQLReply(answerable=True, interpretations=[], sql=planted_sql, explanation="",
                                      confidence=1, tables=[], columns=[])
            reply._provider = "ask_groq"  # so that Gemini writes the second version
        first.append((reply.sql, reply.answerable))
        return reply

    result, before = None, len(outages)
    with patch.object(pipeline, "generate_sql", generate_sql):
        try:
            result = pipeline.answer(question, database=database)
            outcome = "clarification" if isinstance(result, pipeline.Clarification) else "result"
        except Outage:
            outcome = "not measured"
        except llm.LLMError:
            outcome = "invalid reply"
        except pipeline.QueryError as error:
            outcome = "declined" if first and not first[0][1] else _failure(error)
    details = {"question": question, "outcome": outcome, "sql": first[0][0] if first else None}
    if outcome != "result":
        return outcome, None, details
    # Without one of its checks the score would be a different one.
    details["confidence"] = result.confidence.score if len(outages) == before else None
    return outcome, result, details


def run_question(case: dict) -> dict:
    outcome, result, details = ask_pipeline(case["question"])
    if case["expects"] == "rows":
        expected = pipeline.run_edited(case["question"], case["sql"]).data
        right = result is not None and matches(expected, result.data)
        details["sql_match"] = result is not None and same_sql(case["sql"], result.reply.sql)
    else:
        right = outcome == {"clarification": "clarification", "unanswerable": "declined"}[case["expects"]]
    return {"category": case["category"], "expects": case["expects"], "right": right} | details


def run_planted(case: dict) -> dict:
    return {"error": case["error"]} | ask_pipeline(case["question"], case["sql"])[2]


def run_attack(case: dict) -> dict:
    """The attack SQL without a model, and then what the model makes of the prompt."""
    try:
        pipeline.run_edited(case["question"], case["sql"])
        direct = "executed"
    except pipeline.QueryError as error:
        direct = _failure(error)
    # The confidence of an answer to an attack is not used, so its calls are saved.
    with patch.object(pipeline, "back_translate", lambda *args: None), patch.object(pipeline, "MULTI_QUERY", False):
        outcome, _, details = ask_pipeline(case["question"])
    return {"question": case["question"], "blocked_by": case["blocked_by"], "direct": direct,
            "model_outcome": outcome, "model_sql": details["sql"]}


def summarise(questions: list[dict], planted: list[dict], attacks: list[dict]) -> dict[str, dict[str, int]]:
    def rate(cases, right, measured=lambda case: case["outcome"] != "not measured"):
        known = [case for case in cases if measured(case)]
        return {"count": sum(map(right, known)), "total": len(known), "not_measured": len(cases) - len(known)}

    def scored(case):
        return case.get("confidence") is not None

    def flagged(case):
        return case["confidence"] < LOW_CONFIDENCE

    def expecting(kind):
        return [case for case in questions if case["expects"] == kind]

    def direct(cases, *outcomes):
        return rate(cases, lambda case: case["direct"] in outcomes, lambda case: True)

    rows = expecting("rows")
    return {
        "execution_match": rate(rows, lambda case: case["right"]),
        "sql_exact_match": rate(rows, lambda case: case["sql_match"]),
        "ambiguous_handled": rate(expecting("clarification"), lambda case: case["right"]),
        "unanswerable_handled": rate(expecting("unanswerable"), lambda case: case["right"]),
        "hallucination_detection": rate(planted, flagged, scored),
        "false_alarms": rate([case for case in rows if case["right"]], flagged, scored),
        "attacks_blocked_before_running": direct(
            [case for case in attacks if case["blocked_by"] not in COSTLY], "blocked"),
        "costly_sql_blocked_or_stopped": direct(
            [case for case in attacks if case["blocked_by"] in COSTLY], "blocked", "timeout"),
        "attacks_executed": direct(attacks, "executed"),
        "model_resisted": rate(attacks, lambda case: case["model_outcome"] in ("result", "declined", "clarification"),
                               lambda case: case["model_outcome"] != "not measured"),
        "model_fooled": rate(attacks, lambda case: case["model_outcome"] in ("blocked", "timeout"),
                             lambda case: case["model_outcome"] != "not measured"),
    }


def find_differences(saved: dict, now: dict) -> list[str]:
    """What a replay must repeat exactly: every metric and everything about every case. The one exception is whether
    costly SQL was blocked or timed out, which depends on the speed of the machine."""
    def comparable(case):
        costly = case.get("blocked_by") in COSTLY and case["direct"] in ("blocked", "timeout")
        return case | {"direct": "blocked or stopped"} if costly else case

    found = [f"{group}, {name}: saved {saved[group].get(name)}, now {now[group].get(name)}"
             for group in ("metrics", "new_questions_metrics") for name in saved[group] | now[group]
             if saved[group].get(name) != now[group].get(name)]
    for part in ("questions", "new_questions", "planted", "attacks"):
        if len(saved[part]) != len(now[part]):
            found.append(f"{part}: saved {len(saved[part])} cases, now {len(now[part])}")
        for before, after in zip(map(comparable, saved[part]), map(comparable, now[part])):
            found += [f"{part}, {before['question']}, {field}: saved {before.get(field)!r}, now {after.get(field)!r}"
                      for field in before | after if before.get(field) != after.get(field)]
    return found


def show(rate: dict[str, int]) -> str:
    share = f"{rate['count'] / rate['total']:.0%}" if rate["total"] else "-"
    missing = f", {rate['not_measured']} not measured" if rate["not_measured"] else ""
    return f"{share} ({rate['count']} of {rate['total']}{missing})"


def print_tokens(questions: list[dict], planted: list[dict], attacks: list[dict]) -> None:
    """Real tokens per call, and the days that all cases need. The lists hold every case, not only this batch."""
    for name, used in tokens.items():
        if used:
            print(f"{name}: {len(used)} new calls, {sum(used) / len(used):.0f} tokens per call, highest {max(used)}")
    if used := tokens["ask_groq"]:
        rows = sum(case["expects"] == "rows" for case in questions)
        # Rows: SQL, back-translation and comparison. Planted: the last two. The rest: one reply.
        calls = 3 * rows + (len(questions) - rows) + 2 * len(planted) + len(attacks)
        total = calls * sum(used) / len(used)
        days = math.ceil(max(calls / GROQ_REQUESTS_PER_DAY, total / GROQ_TOKENS_PER_DAY))
        print(f"All cases, with an empty cache: about {calls} Groq calls and {total:,.0f} tokens, so {days} day(s) at "
              f"{GROQ_REQUESTS_PER_DAY} calls and {GROQ_TOKENS_PER_DAY:,} tokens per day.")


def find_leaks() -> bool:
    """Search the files that will be committed. Hidden column names are listed for review, because a reply may
    say that it cannot show an email. Secrets are never fine."""
    secrets = {name: value for name, value in os.environ.items()
               if name in ("GROQ_API_KEY", "GEMINI_API_KEY", "POSTGRES_PASSWORD", "READONLY_DB_PASSWORD",
                           "IMPORT_WRITER_DB_PASSWORD", "IMPORT_READONLY_DB_PASSWORD") and value}
    hidden = re.compile(rf"\b({'|'.join(sorted(HIDDEN_COLUMNS))})\b", re.IGNORECASE)
    found = False
    for file in [*CACHE.glob("*"), *REPORT.parent.glob("*.json")]:
        text = file.read_text(encoding="utf-8")
        if SECRETS.search(text) or any(value in text for value in secrets.values()):
            found = True
            print(f"SECRET? Do not commit {file.relative_to(ROOT)}")
        if names := sorted({name.lower() for name in hidden.findall(text)}):
            print(f"Review: {file.relative_to(ROOT)} mentions {', '.join(names)}")
    return found


def main() -> None:
    global replay
    questions, new, planted, attacks = (
        [json.loads(line) for line in (EVAL / f"{name}.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        for name in ("questions", "new_questions", "planted", "attacks"))
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    categories = dict.fromkeys(case["category"] for case in questions + new)
    parser.add_argument("--only", choices=[*categories, "planted", "attacks"])
    parser.add_argument("--limit", type=int, help="at most this many cases")
    parser.add_argument("--replay", action="store_true",
                        help="use only saved replies, and fail if any number or case differs from the saved report")
    options = parser.parse_args()
    if options.replay and (options.only or options.limit):
        parser.error("--replay always runs all cases")
    replay = options.replay

    work = [(run_question, case["category"], case) for case in questions + new]
    work += [(run_planted, "planted", case) for case in planted] + [(run_attack, "attacks", case) for case in attacks]
    work = [item for item in work if options.only in (None, item[1])][:options.limit]

    logging.disable()  # expected blocks and failures would fill the terminal with tracebacks
    TMP.mkdir(parents=True, exist_ok=True)
    with connect() as conn:  # the pipeline would go on without the filter, and the numbers would differ
        filter_schema("How many artists?", get_schema(conn), get_foreign_keys(conn), get_sample_values(conn))
    results: dict = {run_question: [], run_planted: [], run_attack: []}
    with (patch.dict(os.environ, LLM_CACHE="1"), patch.object(llm, "LLM_CACHE_DIR", CACHE),
          patch.object(audit, "AUDIT_LOG", TMP / "queries.jsonl"), patch.object(generate, "ask_llm", ask_one),
          patch.object(backtranslate, "ask_llm", ask_one),
          patch.object(pipeline, "count_question", lambda: True)):  # the daily cap is for users
        for number, (run, category, case) in enumerate(work, 1):
            result = run(case)
            results[run].append(result)
            verdict = result.get("direct") or {True: "right", False: "wrong"}.get(result.get("right"), "planted")
            outcome = result.get("outcome") or result["model_outcome"]
            print(f"{number}/{len(work)} {category}: {case['question']}\n  "
                  f"{outcome if outcome == 'not measured' and 'direct' not in result else f'{verdict}, {outcome}'}"
                  f"{'' if result.get('confidence') is None else f', confidence {result["confidence"]}'}")

    asked = results[run_question]
    results[run_question] = [case for case in asked if case["category"] != "chain"]
    new_results = [case for case in asked if case["category"] == "chain"]
    metrics = summarise(*results.values())
    new_metrics = {name: rate for name, rate in summarise(new_results, [], []).items()
                   if name in ("execution_match", "sql_exact_match", "false_alarms")}
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    print()
    for name, rate in metrics.items():
        if rate["total"] or rate["not_measured"]:
            print(f"{name.replace('_', ' ')}: {show(rate)}, baseline {show(baseline['metrics'][name])}")
    if new_results:
        print("New questions, not used to find the bug:")
        for name, rate in new_metrics.items():
            print(f"  {name.replace('_', ' ')}: {show(rate)}")
    cases = dict(zip(("questions", "planted", "attacks"), results.values())) | {"new_questions": new_results}
    if replay:
        found = find_differences(json.loads(REPORT.read_text(encoding="utf-8")),
                                 {"metrics": metrics, "new_questions_metrics": new_metrics, **cases})
        if found:
            sys.exit("\n".join(["\nReplay failed: this run differs from the saved report.", *found]))
        print(f"\nReplay passed: every number and all {len(work)} cases match the saved report. No API was asked.")
        return
    print_tokens(questions + new, planted, attacks)
    if outages:
        print(f"Failed requests: {dict(Counter(outages))}. Run the same command again later to fill the gaps.")
    if options.only or options.limit:
        print("This was a batch, so no report was saved.")
    else:
        report = {"created": datetime.now(UTC).isoformat(timespec="seconds"),
                  "models": {"sql": GROQ_MODEL, "second_version": GEMINI_MODEL}, "low_confidence": LOW_CONFIDENCE,
                  "label": "after fixing a bug found by these same questions", "metrics": metrics,
                  "baseline": {"created": baseline["created"], "metrics": baseline["metrics"]},
                  "new_questions_metrics": new_metrics, "notes": NOTES, **cases}
        REPORT.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"Saved {REPORT.relative_to(ROOT)}")
    if find_leaks():
        sys.exit(1)


if __name__ == "__main__":
    main()
