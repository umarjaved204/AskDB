# AskDB

Ask a question in plain English. An LLM writes the SQL. Guardrails check it before it runs on a read-only database.

Work in progress. See [PLAN.md](PLAN.md).

Sample data: [Chinook database](https://github.com/lerocha/chinook-database) v1.4.5.

## Run with Docker

Copy `.env.example` to `.env`, and fill in the two free API keys and two database passwords of your choice. Then:

```powershell
docker compose up --build
```

This starts the database, the app at http://localhost:8501 and the API at http://localhost:8000/docs. The first build downloads PyTorch and the embedding model, which takes a while. All ports are open to this computer only.

The database passwords are set when the database is first created. The containers write to `logs/` in this folder. After a change to the code, the example queries or the eval report, build again.

## App without Docker

Only the database runs in Docker here:

```powershell
docker compose up -d postgres
```

Then start the app:

```powershell
python -m streamlit run app/streamlit_app.py
```

Run it from the project folder, so that Streamlit finds the theme in `.streamlit/`. The light or dark theme follows the system, or the setting in the menu at the top right.

## Feedback

Each result can be marked correct or incorrect. The mark, the question and the SQL go to `logs/feedback.jsonl`, which stays on the server. Nothing is used until someone reviews it:

```powershell
python eval/promote.py
```

It shows each marked result. After a yes, a correct one becomes an example query in the prompt (`db/examples.jsonl`) and an incorrect one becomes an eval case with the right SQL (`eval/questions.jsonl`). The same question is never added to both. Restart the app to use new examples.

## Evaluation

Repeat the saved results with Docker, without API keys. It needs only the two database passwords in `.env`:

```powershell
docker compose run --rm --build eval
```

It runs all 101 cases through the real pipeline and database, with the committed model replies. A missing reply ends the run with an error, and no API is ever asked. Every metric and every case must match `eval/reports/report.json` exactly. The one exception: whether SQL that is too costly was blocked or timed out, because that depends on the speed of the machine. This checks that the numbers are repeatable, not how the models would answer today. [What changed since the baseline](docs/eval-changes.md) lists every case.

To run it with your own API keys:

```powershell
python eval/run_eval.py
```

It scores 54 verified questions, 20 planted errors and 17 attacks, and saves `eval/reports/report.json`. The report shows the baseline from before the schema filter fix (`eval/reports/baseline.json`) next to the new run. 10 new questions in `eval/new_questions.jsonl`, not used to find that bug, are scored separately. The Evaluation page of the app shows the saved report. It needs the database and both API keys. Replies are cached in `eval/llm_cache/`, so after a quota limit the same command continues where it stopped. Cases that a provider could not answer count as not measured. `--only lookup --limit 5` runs a small batch without saving a report.

## API

Streamlit does not use the API: it imports the pipeline in `src/askdb/` directly. The API offers the same pipeline to other clients.

```powershell
python -m uvicorn --app-dir src askdb.api.main:app
```

Try it at http://127.0.0.1:8000/docs.

| Endpoint | Returns |
|---|---|
| `POST /v1/query` | SQL, result, confidence, warnings and guardrail checks, or the possible meanings of an ambiguous question |
| `GET /v1/schema` | Tables, columns and joins, without personal columns |
| `GET /v1/history` | The latest 50 queries of one session, with the first 50 rows of each result |

`/v1/query` and `/v1/history` need an `X-Session-Id` header with a random UUID that the client makes and keeps. It is not a login: whoever has the id can read that history.

Each session can ask 10 questions in 10 minutes, and all users together `MAX_QUESTIONS_PER_DAY`, until midnight UTC. Above either limit, the API answers with status `limit_reached`. The app has the same limits. Running edited SQL does not count, because it asks no AI service. The settings are in `src/askdb/config.py`.

A page reload or a new id starts a new session, so only the daily limit is a hard one.

## Checks on GitHub

Every pull request and every push to `main` runs the tests, the eval replay from a clean checkout, `pip-audit` on the installed packages and a gitleaks scan of the whole Git history. No API keys are needed. The workflow is `.github/workflows/ci.yml`.

## Known limits

The checks on a result do not warn when:

- The data covers only part of the dates in the question. "Sales from 2019 to 2021" gives the sales of 2021, because the data starts in 2021.
- The result has no rows.
- Both models make the same mistake. The comparison of two SQL versions finds only mistakes that one of them makes.
- `COUNT(*)` counts order lines but the question was about orders. The same SQL is correct when the question is about lines.

The two SQL versions can also be reported as different when both are acceptable, such as the best support rep in one and all three ranked in the other. Both results are shown, and this alone does not make the confidence low.
