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

## DESIGN REFERENCE (applies from milestone 4.2)
Images in docs/design/: master-reference.png (overall look: sidebar, header, cards, badges, spacing; reproduce faithfully), states-poster.png (layout of each state: success, low confidence with two results, loading, empty, blocked, personal-data blocked, clarification, error, schema, evaluation), dark-mobile-reference.png (dark mode, phone width, 7-check guardrail card).
All numbers, names, SQL and text in the images are MOCK-UPS. Never copy them as data. Everything shown comes from the real pipeline. The real confidence breakdown always sums to the score.
Priority: images decide appearance; PLAN.md decides content and behaviour; security, privacy and accuracy rules win over both.
Not shown in the images, build in the same style: an Edit SQL button making the SQL editable with a Run edited SQL button; an Edited by you label with no confidence score after an edited run; a session history panel with status chips (Answered, Blocked, Error, Edited by you, Clarification). Not-checked guardrail items use a neutral grey icon, never a green check. The Evaluation page shows No evaluation run yet until real results exist. Use one theme only (follow Streamlit's), not two toggles.
Tokens: background #F5F7FA, panel #FFFFFF, border #E3E8EF, text #1F2937, primary #356AE6, success #168C53, warning #F59E0B (dark text on it), danger #D64545. Fonts: Inter (UI), JetBrains Mono (code). 4px spacing grid. Radius 8/10/12px.
