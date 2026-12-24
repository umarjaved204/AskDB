# AskDB: rules for Claude Code

PLAN.md is the source of truth for scope.

## Hard rules
- $0 only: Groq and Gemini free tiers. No paid APIs, hosting or services.
- Windows 11, PowerShell 5.1, Python 3.12. The user runs all terminal commands: give labelled, copy-ready blocks with exactly one command per block, and don't assume success until confirmed.
- Git: never commit, push, merge, or create branches or PRs. Give the commands instead. No Co-Authored-By or "Generated with" lines.
- One phase at a time; wait for "go". Build only what PLAN.md lists. No new dependencies without saying why.
- Short output. Don't re-read known files, print whole files, or explain the diff.
- Keys only in local `.env` (gitignored). `.env.example` has no real values.

## Architecture
- All logic in `src/askdb/`; FastAPI (`src/askdb/api/`) and Streamlit (`app/`) both import it.
- `guardrails/` must not import the LLM code.
- Guardrails: sqlglot parsing, SELECT only, one statement, tables and columns exist in the real schema, row limit, nesting limit, EXPLAIN scan limit, timeout, read-only PostgreSQL transaction and SELECT-only role.
- The question is untrusted input. Guardrails check the generated SQL, not the question. Never expose the system prompt.
- Friendly errors in the UI; details only in server-side logs.

## Workflow
- At the start of each phase, write a short plan and wait for "go". Split it into small milestones in PLAN.md if needed, each one working, checked and committed separately. Stop after each milestone.
- One branch per milestone, off an up-to-date `main`, named `phase-0.1-postgres`. Push it, open a PR into `main`, and merge the PR before starting the next. Give the branch, push, PR and merge commands each time.
- After each milestone, 3-5 lines: what exists, how to run it, what to check, git commands.
- Phase 2: write tests first from the attack cases, then the checks.
- Phase 4: follow the user's design brief. Build every state: loading, empty, success, error, blocked.
