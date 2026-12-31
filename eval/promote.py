"""Review the marks that users gave. Correct results can become example queries in the prompt, incorrect ones
eval cases. Nothing is added without a yes for that entry. Run: python eval/promote.py"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "src"))

from askdb import feedback, pipeline  # noqa: E402  (needs the path above)
from askdb.config import MAX_ROWS  # noqa: E402
from askdb.prompts import EXAMPLES, EXAMPLES_FILE  # noqa: E402

QUESTIONS_FILE = ROOT / "eval" / "questions.jsonl"
NEW_FILE = ROOT / "eval" / "new_questions.jsonl"  # the fair test after the schema filter fix
PHASE1_FILE = ROOT / "tests" / "fixtures" / "phase1_queries.json"
# Eval cases where the right outcome is not a result, and their category.
NO_SQL = {"clarification": "ambiguous", "unanswerable": "unanswerable"}


def clean(text: str) -> str:
    """Hidden characters are made visible, so that untrusted text cannot change what the reviewer sees."""
    return "".join(char if char.isprintable() or char == "\n" else ascii(char)[1:-1] for char in text)


def _key(question: str) -> str:
    return " ".join(question.casefold().split()).rstrip("?!. ")


def _read(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _append(path: Path, case: dict) -> None:
    text = path.read_text(encoding="utf-8")
    with open(path, "a", encoding="utf-8", newline="\n") as file:
        file.write(("\n" if text and not text.endswith("\n") else "") + json.dumps(case) + "\n")


def _find_duplicate(question: str, correct: bool) -> str | None:
    """A question in both sets would make the eval numbers too good: the prompt would hold the answer."""
    examples = [text for text, _ in EXAMPLES] + [case["question"] for case in _read(EXAMPLES_FILE)]
    cases = [case["question"] for case in _read(QUESTIONS_FILE) + _read(NEW_FILE)]
    if correct:  # the phase 1 questions are test questions too
        cases += [case["question"] for case in json.loads(PHASE1_FILE.read_text(encoding="utf-8"))]
    for name, questions in (("an example query", examples), ("a test question", cases)):
        if _key(question) in map(_key, questions):
            return f"This is already {name}."
    return None


def promote(entry: dict) -> bool:
    """Run the SQL again, show the result, and add the entry after a yes. Return whether it was added."""
    question, correct = " ".join(entry["question"].split()), entry["correct"]
    if problem := _find_duplicate(question, correct):
        print(problem)
        return False
    if correct:
        sql = re.sub(rf"\s+LIMIT {MAX_ROWS}$", "", entry["sql"])  # added by the guardrail, not by the question
    else:
        print(f"Paste the correct SQL, or type {' or '.join(NO_SQL)}. Then press Enter on an empty line.")
        sql = "\n".join(iter(input, "")).strip()
    case = {"question": question, "sql": sql}
    if not correct and sql.lower() in NO_SQL:
        case = {"question": question, "category": NO_SQL[sql.lower()], "expects": sql.lower()}
    else:
        try:
            data = pipeline.run_edited(question, sql).data
        except pipeline.QueryError as error:
            print(error)
            return False
        print(f"\n{clean(data.head(20).to_string(index=False))}\n({len(data)} rows)")
        if correct and (data.empty or data.iloc[0].isna().any()):
            print("An example query needs a result without empty values.")
            return False
        if not correct:
            if len(data) == MAX_ROWS:
                print(f"The result was cut at {MAX_ROWS} rows. An eval case needs the whole result.")
                return False
            rows = [[None if value is None else str(value) for value in row] for row in data.to_numpy()]
            case |= {"category": "feedback", "expects": "rows", "rows": rows}
    path = EXAMPLES_FILE if correct else QUESTIONS_FILE
    if input(f"Is this right, and free of personal data? Add it to {path.name}? [y/N] ").strip().lower() != "y":
        return False
    _append(path, case)
    print("Added.")
    return True


def main() -> None:
    entries = feedback.read_unreviewed()
    print(f"{len(entries)} to review.")
    for entry in entries:
        print(f"\nMarked {'CORRECT' if entry['correct'] else 'INCORRECT'}"
              f"{' (SQL edited by the user)' if entry['edited'] else ''}\n"
              f"Question: {clean(entry['question'])}\n{clean(entry['sql'])}\n")
        choice = input("p = promote, r = reject, q = quit, Enter = decide later: ").strip().lower()
        if choice == "q":
            break
        if choice == "r" or (choice == "p" and promote(entry)):
            feedback.save(entry["id"], reviewed=True)


if __name__ == "__main__":
    main()
