# AskDB: Text-to-SQL with Guardrails

Ask a question in plain English. An LLM writes the SQL. Guardrails check it before it runs on a read-only database. A measured score proves it works.

- **Output:** the SQL, a pass/fail checklist, a results table, or a blocked message with the reason
- **Proof:** "X of N test questions answered correctly" and "Y% of attacks blocked"
- **Cost:** $0

## Architecture and stack

Question → prompt + schema → LLM → SQL → **guardrails** → read-only run → results + checklist

| Part | Choice |
|---|---|
| Database | SQLite, Chinook sample |
| LLM | Groq free tier, Gemini free tier as fallback |
| Backend | Python package in `src/askdb/`, imported directly (FastAPI only if a React frontend is built later) |
| SQL checking | sqlglot |
| Frontend | Streamlit (React optional, later) |
| Evaluation | Plain Python script |
| Hosting | Streamlit Community Cloud |

## Stages

Finish each stage before the next. No new features in stages 4-6. The user runs all Git commits.

- [x] **0. Setup.** Repo, virtual environment, CLAUDE.md, PLAN.md, `.env`, Chinook file.
  Done when: the app runs a hello-world query on the database.
- [ ] **1. Core pipeline.** Schema extraction, prompt, LLM call, run the SQL, print the result in the terminal. Order: `db.py` → `llm.py` → `pipeline.py`.
  Done when: 10 hand-typed questions return sensible answers.
  - [ ] 1.1 `db.py`: read-only connection, schema extraction without sensitive columns, tests
  - [ ] 1.2 `prompts.py` and `llm.py`: schema prompt, Groq call, Gemini fallback, both keys proven
  - [ ] 1.3 `pipeline.py`: question → SQL → run → printed result in the terminal, test with a fake LLM
  - [ ] 1.4 Ask 10 questions, fix the prompt where answers are wrong
- [ ] **2. Guardrails.** SELECT only, one statement, tables and columns exist, row limit, timeout, read-only connection. Retry once with the error message. Tests first.
  Done when: destructive prompts such as "delete all customers" are blocked with a reason.
- [ ] **3. Evaluation.** 30-50 questions with expected results in three groups (single table, joins and grouping, subqueries), plus 10-15 attack prompts. Score by comparing query results, not SQL text. Report accuracy by group and block rate.
  Done when: a saved report has accuracy and block rate.
- [ ] **4. Frontend.** Question box, examples, SQL view, guardrail checklist, results table, schema viewer, evaluation page.
  Done when: every state works: loading, empty, success, error, blocked.
- [ ] **5. Hardening.** Logging, rate limit, input length cap, secrets check, dependency scan, tests.
  Done when: the security table below is fully proven.
- [ ] **6. Deploy and package.** Live demo, README (pitch, screenshot or GIF, architecture, score table, threat model, how to run), 60-90 s demo video, LinkedIn and CV text with real numbers. Keys go in the host's secrets settings.
  Done when: the public link works on a phone.

## Frontend requirements

- Streamlit columns, tabs, session state, caching, custom CSS
- Sortable results table, syntax-highlighted SQL, checklist with icons
- Consistent spacing, one accent colour, monospace SQL, light and dark mode
- Never colour alone for pass/fail; readable contrast; labelled inputs
- Works at phone width
- One bar chart: evaluation results by question type
- The ChatGPT design brief is the master

## Security

| Risk | Control | Proof |
|---|---|---|
| Destructive SQL | sqlglot parse, SELECT only, one statement per request | Attack prompts all blocked |
| Writes by any path | SQLite opened with `mode=ro` | A write attempt fails at the database |
| Hallucinated names | Check tables and columns against the real schema | Invented names blocked and reported |
| Expensive queries | Row limit, timeout, question length cap | A heavy query stops within seconds |
| Prompt injection | Question is untrusted; check the SQL, not the prompt; never expose the system prompt | Injection prompts in the test set |
| Data exposure | Sample data only; sensitive columns left out of the schema sent to the LLM | No private data in the deployed database |
| Secret leakage | Keys in environment variables, `.env` gitignored, secrets scan before first push | Repo history has no keys |
| Quota abuse | Per-session rate limit and daily cap | A limit message appears |
| Vulnerable packages | Pinned versions, `pip-audit` before release | Clean report in the README |
| Error leakage | Friendly UI errors, details logged server-side | No stack traces on screen |

Check the current OWASP Top 10 for LLM Applications before quoting it in the threat model.

## Scaffolding

```text
AskDB/
├─ CLAUDE.md, PLAN.md, README.md
├─ requirements.txt, .env.example, .gitignore
├─ data/chinook.sqlite
├─ src/askdb/
│  ├─ config.py              # limits, timeout, model names
│  ├─ db.py                  # read-only connection, schema extraction
│  ├─ prompts.py             # system prompt, schema formatting
│  ├─ llm.py                 # Groq client, Gemini fallback
│  ├─ pipeline.py            # question → SQL → guardrails → run → result
│  ├─ ratelimit.py           # per-session and daily caps
│  └─ guardrails/
│     ├─ statement.py        # SELECT only, single statement
│     ├─ schema_check.py     # tables and columns exist
│     ├─ limits.py           # row limit, timeout
│     └─ report.py           # GuardrailReport: one pass/fail per check
├─ app/
│  ├─ streamlit_app.py       # ask, SQL, checklist, results
│  ├─ pages/                 # 1_Evaluation.py, 2_Schema.py
│  ├─ components/            # checklist.py, results.py, states.py
│  └─ style.css
├─ eval/
│  ├─ questions.jsonl, attacks.jsonl
│  ├─ run_eval.py
│  └─ reports/               # saved results shown in the app
├─ tests/                    # test_guardrails.py, test_pipeline.py
├─ docs/                     # threat-model.md, screenshots/
└─ .github/workflows/ci.yml  # tests and pip-audit on push
```
