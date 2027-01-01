"""Ask 15 questions about one other dataset, imported like a user's own files: python eval/run_import_check.py
Runs once. After a quota limit, the same command goes on where it stopped: the replies and the import are kept.
An import of your own is never replaced or deleted. At the end, the import of this check is deleted."""
import hashlib
import json
import logging
import os
import sys
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from unittest.mock import patch

import pandas as pd
from sqlalchemy.exc import SQLAlchemyError

import run_eval  # first: it also makes askdb importable
from askdb import generate, imports, llm, pipeline
from askdb.config import GEMINI_MODEL, GROQ_MODEL, IMPORT_DB_NAME
from askdb.csv_files import Table, read_files
from askdb.guardrails import audit
from askdb.validation import backtranslate

DATA = run_eval.EVAL / "imported"
QUESTIONS = run_eval.EVAL / "import_questions.jsonl"
CACHE = run_eval.EVAL / "import_llm_cache"  # committed, and apart from the replies of the Chinook eval
REPORT = run_eval.EVAL / "reports" / "import_check.json"  # committed
SHOWN_ROWS = 20  # of a wrong answer, in the report

NOTES = [
    "One small dataset and one run. Not part of the Chinook numbers.",
    "No links were suggested: columns such as airport_ref and iso_country do not end in _id. The model works out the "
    "joins from the names, and the answer checks that need foreign keys do not run.",
    "The confidence score is not validated on imports.",
    "The model never sees values, so it has to guess codes such as large_airport, yes or CON.",
    "Expected answers were fixed before the run. A disputed one is reported as it ran.",
]


def normalise(data: pd.DataFrame) -> pd.DataFrame:
    """The one form in which answers are stored and compared, from SQL and from pandas.
    Numbers: rounded to 2 decimals, half away from zero, without zeros at the end. Text: without spaces around it,
    also when it looks like a number. Empty text, NULL and NaN: None."""
    def cell(value):
        if isinstance(value, str):
            return value.strip() or None
        if pd.isna(value):
            return None
        if isinstance(value, bool):
            return str(value).lower()
        rounded = f"{Decimal(str(value)).quantize(Decimal('0.01'), ROUND_HALF_UP):f}".rstrip("0").rstrip(".")
        return "0" if rounded == "-0" else rounded
    return pd.DataFrame([[cell(value) for value in row] for row in data.astype(object).to_numpy()],
                        columns=data.columns, dtype=object)


def read_questions() -> list[dict]:
    return [json.loads(line) for line in QUESTIONS.read_text(encoding="utf-8").splitlines() if line.strip()]


def hash_questions(cases: list[dict]) -> str:
    """Of the questions with their expected answers. Line endings do not change it."""
    return hashlib.sha256(json.dumps(cases, sort_keys=True).encode()).hexdigest()


def read_tables() -> tuple[list[Table], dict[str, dict[str, list[str]]], str]:
    """The tables to store, the columns to keep and leave out, and the fingerprint of both."""
    files = [(path.name, path.read_bytes()) for path in sorted(DATA.glob("*.csv"))]
    choice = json.loads((DATA / "columns.json").read_text(encoding="utf-8"))
    tables = read_files(files)
    listed = {name: sorted(columns["keep"] + columns["leave_out"]) for name, columns in choice.items()}
    if listed != {table.name: sorted(column.name for column in table.columns) for table in tables}:
        sys.exit("columns.json must name every column of the files once.")
    hashes = [[name, hashlib.sha256(content).hexdigest()] for name, content in files]
    fingerprint = hashlib.sha256(json.dumps([hashes, choice], sort_keys=True).encode()).hexdigest()
    return imports.leave_out(tables, {name: columns["leave_out"] for name, columns in choice.items()}), choice, fingerprint


def confirm(tables: list[Table], choice: dict, links: list[imports.Link]) -> None:
    """The same facts as on the Import Data page, before anything is stored."""
    for table in tables:
        print(f"\n{table.name} ({table.filename}, {len(table.rows)} rows)")
        print(f"  Stored: {', '.join(f'{column.name} {column.type}' for column in table.columns)}")
        print(f"  Left out: {', '.join(choice[table.name]['leave_out']) or 'none'}")
        if personal := [column.name for column in table.columns if imports.looks_personal(column.name)]:
            print(f"  Stored, although the name looks personal: {', '.join(personal)}")
    print(f"\nLinks: {', '.join(f'{a}.{b} = {c}.{d}' for a, b, c, d in links) or 'none found'}")
    print("The questions, names and types go to Groq and Gemini, never values of the files. The import is deleted at "
          "the end; the saved replies stay.")
    if input("Type import to store these files and start: ").strip().lower() != "import":
        sys.exit("Nothing was stored.")


def run_case(case: dict) -> dict:
    outcome, result, details = run_eval.ask_pipeline(case["question"], database=IMPORT_DB_NAME)
    extra = {}
    if case["expects"] == "rows":
        actual = None if result is None else normalise(result.data)
        right = actual is not None and run_eval.matches(pd.DataFrame(case["rows"], columns=case["columns"]), actual)
        if actual is not None and not right:
            extra["returned"] = actual.head(SHOWN_ROWS).to_numpy().tolist()
    else:
        right = outcome == {"clarification": "clarification", "unanswerable": "declined"}[case["expects"]]
    return {"category": case["category"], "expects": case["expects"], "right": right} | details | extra


def main() -> None:
    if REPORT.exists():
        sys.exit("The check already ran: its report is saved. It runs only once.")
    if missing := [name for name in ("IMPORT_WRITER_DB_PASSWORD", "IMPORT_READONLY_DB_PASSWORD", "GROQ_API_KEY",
                                     "GEMINI_API_KEY") if not os.getenv(name)]:
        sys.exit(f"Missing in .env: {', '.join(missing)}")
    cases = read_questions()
    tables, choice, fingerprint = read_tables()
    marker = f"check-{fingerprint}-"
    links = imports.suggest_links(tables)

    logging.disable()  # expected failures would fill the terminal with tracebacks
    run_eval.TMP.mkdir(parents=True, exist_ok=True)
    run_eval.outages.clear()
    try:
        stored = imports.current()
        if stored is None:
            confirm(tables, choice, links)
            stored = imports.store(tables, links, marker)
        elif stored.id.startswith(marker):
            print("The import of this check is still stored. Going on with it.")
        else:
            sys.exit("Another import is stored, so nothing was changed. To run this check, delete that import on the "
                     "Import Data page first.")
        results = []
        with (patch.dict(os.environ, LLM_CACHE="1"), patch.object(llm, "LLM_CACHE_DIR", CACHE),
              patch.object(audit, "AUDIT_LOG", run_eval.TMP / "import_queries.jsonl"),
              patch.object(generate, "ask_llm", run_eval.ask_one),
              patch.object(backtranslate, "ask_llm", run_eval.ask_one),
              patch.object(pipeline, "count_question", lambda: True)):  # the daily cap is for users
            for number, case in enumerate(cases, 1):
                result = run_case(case)
                now = imports.current()
                if now is None or now.id != stored.id:
                    sys.exit("The stored import was changed during the run, so the check stopped. No report was saved.")
                results.append(result)
                print(f"{number}/{len(cases)} {case['question']}\n  {'right' if result['right'] else 'wrong'}, "
                      f"{result['outcome']}")
    except (SQLAlchemyError, pipeline.UnavailableError):
        sys.exit("The database cannot be reached. Start it and run the same command again.")
    except imports.ImportFailed as error:
        sys.exit(str(error))
    if run_eval.outages:
        sys.exit("\nNot finished: a provider is out of quota or unavailable, so no report was saved. The import and the "
                 "saved replies are kept. Run the same command again later.")

    def rate(expects: str) -> dict[str, int]:
        asked = [result["right"] for result in results if result["expects"] == expects]
        return {"count": sum(asked), "total": len(asked)}

    metrics = {"execution_match": rate("rows"), "ambiguous_handled": rate("clarification"),
               "unanswerable_handled": rate("unanswerable")}
    REPORT.write_text(json.dumps({
        "created": datetime.now(UTC).isoformat(timespec="seconds"), "dataset": "OurAirports, five Nordic countries",
        "models": {"sql": GROQ_MODEL, "second_version": GEMINI_MODEL}, "files_fingerprint": fingerprint,
        "questions_hash": hash_questions(cases), "columns": choice, "suggested_links": links,
        "unconfirmed_links": stored.unconfirmed, "metrics": metrics, "notes": NOTES, "questions": results,
    }, indent=2) + "\n", encoding="utf-8", newline="\n")
    print()
    for name, value in metrics.items():
        print(f"{name.replace('_', ' ')}: {value['count']} of {value['total']}")
    print(f"Saved {REPORT.name}")
    with patch.object(run_eval, "CACHE", CACHE):
        leaks = run_eval.find_leaks()
    try:
        imports.delete(stored.id)
        print("The import of this check was deleted.")
    except imports.ImportFailed as error:
        sys.exit(f"The report is saved, but the import could not be deleted: {error}")
    if leaks:
        sys.exit(1)


if __name__ == "__main__":
    main()
