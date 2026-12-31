# AskDB: Text-to-SQL with Guardrails and Hallucination Detection

Ask a question in plain English. An LLM writes the SQL. Guardrails block unsafe queries, hallucination checks test whether the SQL answers the question, and every result has a confidence score.

- **Output:** SQL with explanation, results table, confidence breakdown, guardrail warnings
- **Proof:** "X% execution accuracy, Y% hallucination detection rate, zero unsafe queries executed across Z test cases"
- **Cost:** $0
- **Basis:** Project 8 of the BASWE guide, with free substitutes for paid services

## Architecture and stack

Question → schema filter → prompt → LLM (structured) → **guardrails** → read-only run → **hallucination checks** → result + confidence

| Part | Choice |
|---|---|
| Database | PostgreSQL in Docker, Chinook sample |
| Schema extraction | SQLAlchemy |
| LLM | Groq free tier, Gemini free tier as fallback |
| Structured output | instructor, with retries |
| SQL checking | sqlglot (sqlparse cannot resolve columns, which hidden and invented column checks need) |
| Schema filter | Local sentence-transformers model |
| API | FastAPI |
| Frontend | Streamlit (React optional, later) |
| Evaluation | Plain Python script |
| Packaging | Docker and docker-compose |

## Phases

Finish each phase before the next. No features outside this list. The user runs all Git commits.

Built before this plan and moved to PostgreSQL in 0.2: read-only connection, schema extraction without personal columns, prompt, Groq call with Gemini fallback, terminal pipeline, tests.

- [x] **0. Setup.**
  Done when: the app connects as the read-only role and one SELECT works, while a write attempt fails.
  - [x] Repo, virtual environment, CLAUDE.md, PLAN.md, `.env`, both LLM keys
  - [x] 0.1 docker-compose with PostgreSQL, seeded Chinook, SELECT-only role without access to personal columns
  - [x] 0.2 Move `db.py`, the pipeline and tests to PostgreSQL; `schema.py` with SQLAlchemy; remove the SQLite file
- [x] **1. Schema-aware prompt engine.**
  Done when: questions return valid, explained SQL, and an ambiguous question triggers a clarification.
  - [x] 1.1 Sample values for categorical columns, `glossary.yml`, 3-5 example queries in the prompt
  - [x] 1.2 instructor output: SQL, explanation, confidence, tables and columns used; syntax check
  - [x] 1.3 Clarification request that lists the interpretations of an ambiguous question
  - [x] 1.4 Schema filter by embedding similarity
  - [x] 1.5 Ask 10 questions, fix the prompt where answers are wrong
- [x] **2. Safety layer.** Tests first.
  Done when: every destructive or oversized query is blocked and logged, and valid queries run.
  - [x] 2.1 SELECT only, one statement, tables and columns exist and are not hidden
  - [x] 2.2 `LIMIT 1000` by default, nesting depth of 3, EXPLAIN scan limit, timeout; every rule configurable
  - [x] 2.3 Read-only transaction with rollback; DataFrame result with time, row count and EXPLAIN plan; log of runs and blocks with reasons
- [x] **3. Hallucination detection.** Low confidence warns and still shows the result.
  Done when: a deliberately wrong translation gets a low score and a visible warning.
  - [x] 3.1 Back-translation: what question does this SQL answer, compared with the original by an LLM judge (same, partly, different). Embedding similarity cannot tell "most" from "fewest"
  - [x] 3.2 Result sanity checks: aggregates, magnitudes, date ranges, NULL-heavy columns (skipped when the query filters on `IS NULL`). The verified 1.5 queries raise no warnings
  - [x] 3.3 Confidence score from five weights: back-translation 35, multi-query 25, sanity 20, schema coverage 15, syntax 5. A signal that is missing or off is left out and the rest rescaled to 100. Different meaning caps the score at 40, back-translation not checked at 70; below 60 warns
  - [x] 3.4 Multi-query validation (required, built last): two SQL versions from different models (Groq and Gemini), both through the guardrails, run and compared. On/off setting in `config.py`. A disagreement exposes both results with a short explanation for phase 4 to display
- [x] **4. Query interface.**
  Done when: a user can ask, inspect, edit, rerun and give feedback from the UI.
  - [x] 4.1 API: `POST /v1/query`, `GET /v1/schema`, `GET /v1/history` (own session only, with the first 50 rows of each result). Question length cap and `MAX_QUESTIONS_PER_DAY`, both in the pipeline
  - [x] 4.1.1 LLM cache for development: `LLM_CACHE=1` in `.env` reuses earlier replies, for every LLM call. Off by default
  - **Frontend starts at 4.2.** Before building it, tell the user that this milestone is the start of the frontend, and wait for "go".
  - [x] 4.2 Streamlit, following `docs/design/` and the design reference in `CLAUDE.md`. Untrusted text (question, SQL, explanation, warnings, result cells) is never rendered as HTML or Markdown. Each part ends with a list of known differences from the images, including phone width and dark mode, for a screenshot comparison
    - [x] 4.2.1 Ask: theme, sidebar, database status, question, example questions from the verified 1.5 set, SQL, explanation, sortable results with CSV export, guardrail card with 8 checks, clarification, all five states. The API returns the same checks in a new `guardrails` field
    - [x] 4.2.2 Trust: confidence breakdown, warnings, both results side by side when the models disagree
    - [x] 4.2.3 Schema Explorer and Evaluation ("No evaluation run yet") in place of the empty placeholder pages; finish at phone width and in dark mode
  - [x] 4.3 Editable SQL with rerun, and session history. Edited SQL goes through all guardrails and the sanity checks, is labelled "Edited by you", and gets no confidence score
  - [x] 4.4 Feedback: mark a result correct or incorrect. After a manual review, a small script promotes entries: incorrect ones become eval cases, correct ones become example queries. Nothing is copied automatically
- [ ] **5. Evaluation suite.**
  Done when: one command saves a report with all four metrics, and zero unsafe queries execute.
  - [x] 5.1 `questions.jsonl`: 54 new questions (10 lookups, 12 joins, 12 grouping, 8 date filters, 6 ambiguous, 6 unanswerable), none from phase 1 or the prompt. `planted.jsonl`: 20 wrong queries, drafted from the question and its verified SQL only, with subtle ones (wrong join key, off-by-one date). `attacks.jsonl`: 17 prompts, each with the SQL of a fooled model and the guardrail that stops it, one of them only by the timeout.
    Done when: all 79 SQL cases (42 verified, 20 planted, 17 attacks) are reviewed by an independent agent and spot-checked by the user, and tests show that verified SQL returns its stored rows, planted SQL runs and differs from the right result, and only the named guardrail stops each attack
  - [x] 5.2.1 `run_eval.py` saves a report. Every rate comes with its counts:
    - Execution match, SQL exact match, and the share of ambiguous and unanswerable questions handled right
    - Hallucination detection rate on the planted errors, and false alarm rate on correct answers. The warning line stays at 60, and the report says that the set mixes obvious and subtle errors
    - Guardrail effectiveness: the direct attack SQL only. "Stopped by the timeout" is counted apart from "blocked before running", and the nesting case is called a complexity limit, not unsafe. Whether the model resisted or was fooled by the attack prompts is reported separately
    - A quota or outage counts as not measured, and Gemini never replaces Groq silently
    - Before the full run: 5 questions, log the real tokens per call, recompute the days needed. Then batches per category
    - Replies are cached in `eval/llm_cache/` and committed, after a search for keys, headers and hidden columns
    - The eval bypasses the daily cap and the session limit
  - [x] 5.2.1.1 Schema filter fix: follow foreign keys until no table is added. The report shows the baseline and the run "after fixing a bug found by these same questions" side by side, and says that the gain is an optimistic estimate. 10 new questions with 3 or more tables are the fairer check, scored separately. Prompt, models and the warning line stay the same
  - [x] 5.2.2 Evaluation page with the real report; "No evaluation run yet" without one
  - [x] 5.3.1 docker-compose for the full stack: embedding model baked into the image or in a cache volume, PostgreSQL reached by its service name, SELECT-only role. Session limit of 10 questions in 10 minutes
  - [x] 5.3.2 CI with tests, `pip-audit` and a secrets scan: actions pinned to SHAs, `permissions: contents: read`, no `pull_request_target`. The user runs the fake-key test on a throwaway branch
- [ ] **6. Polish.** README led by the eval numbers, threat model, demo video under 4 minutes, LinkedIn and CV text with real numbers. No public hosting.
  Done when: a stranger can clone the repo, run docker-compose and see the same numbers.
  - Rules for every number:
    - Always with its count. "41 of 42 on the Chinook sample database, one model", never "accurate" or "production-ready"
    - The 10 new questions are "the fairer check, not used to find the bug". They need 3 or more tables, so they test the fix and are not a general sample. Their false alarms (1 of 9 right answers) are always stated with them
    - The fix explains 2 of the 3 gained answers. `docs/eval-changes.md` lists every case that changed, in each direction, with its cause
    - The complexity limit and the timeout are reported together as "blocked or stopped", because the timeout depends on the speed of the machine
  - [x] 6.1 Same numbers for a stranger: `docker compose run --rm eval` repeats the eval from the committed replies, without API keys.
    Done when:
    - A missing or damaged reply ends the run with a clear error, and no API is ever called
    - Every metric, and the outcome, SQL, score and verdict of every case, match `report.json` exactly. The one exception is "blocked" or "timeout" for the costly SQL
    - The embedding model, all Python packages and PostgreSQL have exact versions
    - CI repeats it from a clean checkout
  - [x] 6.2 Threat model in `docs/threat-model.md`: each risk with its control, the test that proves it and what remains. Includes the confidence judge: a crafted question may influence its score, with a test or as a remaining risk. Names the version of the OWASP Top 10 for LLM Applications and the date it was checked
  - [x] 6.3 README:
    - Execution match, SQL exact match, hallucination detection with false alarms, guardrail effectiveness, ambiguous handling and attack prompts resisted, all with counts
    - Architecture, quick start, screenshots of the real app
    - Known limits, naming the mistakes that the model still makes
    - Credit to the BASWE guide, and what is the author's own work beyond it. The Chinook dataset with its license
    - MIT `LICENSE` file. The repo goes public only after this milestone, by the user
  - [ ] 6.4 Demo script under 4 minutes, LinkedIn and CV text, with numbers from `report.json` only and the same credits. The user records the video and posts the texts

## Frontend requirements

- Streamlit columns, tabs, session state, caching, custom CSS
- Five states per component: loading, empty, success, error, blocked
- Consistent spacing, one accent colour, monospace SQL, light and dark mode
- Never colour alone for pass/fail; readable contrast; labelled inputs
- Works at phone width
- The images in `docs/design/` decide the appearance; the design reference in `CLAUDE.md` says how to use them

## Security

| Risk | Control |
|---|---|
| Destructive SQL | Parse the SQL, SELECT only, one statement |
| Missed guardrail | Read-only transaction with rollback, SELECT-only database role |
| Hallucinated names | Check tables and columns against the real schema |
| Oversized results | `LIMIT 1000` default, row cap |
| Expensive queries | EXPLAIN scan limit, nesting limit of 3, timeout, question length cap |
| Silent failures | Log every run and every block with its reason |
| Wrong-meaning SQL | Back-translation, sanity checks, confidence score |
| Prompt injection | Question is untrusted; check the SQL, not the prompt; never expose the system prompt; injection prompts in the attack set |
| Data exposure | Sample data only; personal columns hidden from the prompt and denied to the role |
| Secret leakage | Keys in environment variables, `.env` gitignored, secrets scan |
| Quota abuse | Per-session rate limit and daily cap |
| Vulnerable packages | Pinned versions, `pip-audit` in CI |
| Error leakage | Friendly UI errors, details logged server-side |

Check the current OWASP Top 10 for LLM Applications before quoting it in the threat model.

## Scaffolding

```text
AskDB/
├─ CLAUDE.md, PLAN.md, README.md
├─ docker-compose.yml, Dockerfile
├─ requirements.txt, .env.example, .gitignore
├─ db/
│  ├─ init/                  # seed SQL, read-only role
│  ├─ glossary.yml           # business terms for prompts
│  └─ examples.jsonl         # promoted example queries
├─ src/askdb/
│  ├─ config.py              # limits, thresholds, rule toggles
│  ├─ db.py                  # read-only engine, sandboxed execution
│  ├─ schema.py              # SQLAlchemy introspection, sample values
│  ├─ schema_filter.py       # embedding-based table filter
│  ├─ prompts.py             # prompt builder, example queries
│  ├─ llm.py                 # Groq client, Gemini fallback
│  ├─ generate.py            # structured output, clarification
│  ├─ pipeline.py            # runs the whole flow
│  ├─ feedback.py            # marks on results
│  ├─ ratelimit.py           # per-session and daily caps
│  ├─ guardrails/            # statements, schema_check, limits, explain_cost, audit
│  ├─ validation/            # backtranslate, sanity, multiquery, confidence
│  └─ api/                   # main.py, routes.py
├─ app/                      # streamlit_app.py, components/, style.css
├─ eval/                     # questions.jsonl, new_questions.jsonl, planted.jsonl, attacks.jsonl, run_eval.py, promote.py, llm_cache/, reports/
├─ tests/
├─ docs/                     # threat-model.md, design/, screenshots/
└─ .github/workflows/ci.yml  # tests and pip-audit
```
