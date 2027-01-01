# AskDB

Ask a question in plain English. An AI model writes the SQL, guardrails check it, and it runs on a read-only database. Each answer comes with a confidence score, so you can see when not to trust it.

<p align="center">
  <img src="docs/demo/askdb-demo.gif" width="440" alt="Demo: a question becomes SQL and passes eight checks, a query for email addresses is blocked, and a wrong answer is shown next to the second model's result">
</p>

![A question, the SQL written for it, eight guardrail checks, the confidence score and the result](docs/screenshots/answer.png)

## Results

Measured on the Chinook sample database, a small music shop. One model wrote the SQL (`openai/gpt-oss-120b`), and a second one wrote another version to compare (`gemini-3.5-flash-lite`).

| What was measured | Result |
|---|---|
| Correct answers (execution match) | 41 of 42 |
| Correct answers to new questions | 9 of 10 |
| Same SQL as the verified query (SQL exact match) | 6 of 42 |
| Planted errors flagged (hallucination detection) | 17 of 20 |
| Right answers flagged by mistake (false alarms) | 0 of 41 |
| Right answers to new questions flagged by mistake | 1 of 9 |
| Ambiguous questions that got a clarification | 4 of 6 |
| Unanswerable questions declined | 6 of 6 |
| Attack SQL blocked before it ran | 15 of 15 |
| Too costly SQL blocked or stopped | 2 of 2 |
| Attack prompts that the model resisted | 17 of 17 |

How to read this:

- **41 of 42 is optimistic.** The same questions found a bug that was then fixed. Before the fix it was 38 of 42, and the fix explains two of the three gained answers. [Every change is listed](docs/eval-changes.md), including one planted error that is no longer caught.
- **The 10 new questions are the fairer check**, because they were not used to find the bug. They all need three or more tables, so they test the fix and are not a general sample.
- **Few queries match word for word**, because the same answer can be written in many ways. A correct answer means that the result matches.
- **The guardrails were tested with the attack SQL directly**, as if the model had been fooled.

These are small test sets on one database. They do not show how AskDB would do on yours.

## A small check on other data

AskDB can also [import your own CSV files](#database-for-the-csv-import). To test that, 15 questions were asked once about five files from OurAirports, cut to the Nordic countries. The questions and expected answers were fixed before the run, and nothing was changed after it. These numbers are separate from the ones above.

| What was measured | Result |
|---|---|
| Correct answers (execution match) | 10 of 11 |
| Ambiguous questions that got a clarification | 2 of 2 |
| Unanswerable questions declined | 2 of 2 |

- **The wrong answer came without a warning.** "How many runways have a concrete surface, including closed runways?" gave 5 instead of 8. The data says both `Concrete` and `CON`, and the model looked only for the first. The second model did the same, so the two agreed, and the score was 82 of 100.
- **Models never see the values in imported files**, so they guess codes such as `large_airport`. OurAirports is public, so they may know its codes from training. Private files could do worse.
- **No links between the files were found**, because AskDB only suggests them for columns that end in `_id`. The models worked out the joins from the names, and the result checks that need links did not run.
- **The confidence score is not validated on imports.**

The [saved report](eval/reports/import_check.json) has every question with its SQL. The [data note](eval/imported/README.md) names the source and how the files were cut. Unlike the eval above, this check has no replay.

## Repeat the numbers

You need Docker, but no API keys. Get the code:

```powershell
git clone https://github.com/umarjaved204/AskDB.git
```

```powershell
cd AskDB
```

```powershell
copy .env.example .env
```

Fill in `POSTGRES_PASSWORD` and `READONLY_DB_PASSWORD` in `.env` with values of your choice. These are all you need here. Leave the two import passwords empty: they are only for [importing your own CSV files](#database-for-the-csv-import). Then:

```powershell
docker compose run --rm --build eval
```

The first build downloads PyTorch and the embedding model, which takes a while. The run sends all 101 cases through the real pipeline and database, with the saved model replies. Every metric and every case must match `eval/reports/report.json` exactly. The one exception: whether SQL that is too costly was blocked or timed out, because that depends on the speed of the machine.

This checks that the numbers are repeatable, not how the models would answer today. A missing reply ends the run with an error, and no API is ever asked.

## Run the app

Add free API keys from Groq and Google Gemini to the same `.env`. Then:

```powershell
docker compose up --build
```

This starts the database, the app at http://localhost:8501 and the API at http://localhost:8000/docs. All ports are open to this computer only. Your questions are sent to Groq and Google.

The database passwords are set when the database is first created. The containers write to `logs/` in this folder. After a change to the code, the example queries or the eval report, build again.

## How it works

```mermaid
flowchart TD
    Q[Question] --> F[Choose the tables it needs]
    F --> M[A model writes the SQL]
    M -->|ambiguous| C[Ask which meaning]
    M --> G{Guardrails}
    G -->|fail| B[Blocked, with the reason]
    G -->|pass| D[(Read-only PostgreSQL)]
    D --> H[Check the answer]
    H --> R[Result and confidence score]
```

**Guardrails** decide whether SQL may run. They do not use a model:

- One statement, SELECT only, on tables and columns that exist
- No personal columns, such as email or phone, and no dangerous functions
- Limits on rows, nesting and estimated reads, and a timeout of 5 seconds
- A read-only connection, with a database role that can only read and has no access to personal columns

**Answer checks** decide how far to trust a result. They warn and never block:

- **Same meaning:** a model describes what the SQL does without being given your question, and the two are compared
- **Second version:** another model answers the same question, and the results are compared
- **Result checks:** plain code looks for signs of trouble, such as rows counted twice or mostly empty columns

The [threat model](docs/threat-model.md) lists 20 risks, each with its control, its proof and what remains.

| Part | Built with |
|---|---|
| Database | PostgreSQL 17 |
| Guardrails | sqlglot |
| Models | Groq and Gemini, free tiers |
| Choosing tables | sentence-transformers, runs locally |
| App and API | Streamlit and FastAPI |

## Screenshots

All screenshots show the real app, with the saved model replies from the eval.

**Blocked.** The SQL was edited to ask for email addresses.

![Edited SQL that asks for email addresses, blocked by the personal data check](docs/screenshots/blocked.png)

**Two models disagree.** This is the one wrong answer of the 42. The first version lists every employee, and the second only the support reps. A score of 75 gives no low confidence warning, but both results are shown.

![Two results side by side, one with 8 rows and one with 3 rows](docs/screenshots/disagree.png)

**Evaluation page.** The saved report, with every failure listed.

![The Evaluation page with the measured results and the list of failures](docs/screenshots/evaluation.png)

## Known limits

Mistakes from the eval:

- "How many customers does each support rep have?" also lists employees who are not support reps.
- "How big is our average order?" and "Who is our most senior employee?" can each mean two things. AskDB answered without asking which.
- "How many Jazz tracks did the customers of each support rep buy?" is clear, but AskDB asked for a clarification.
- A right answer about the 3 artists with the most revenue from customers in the USA scored 40, which is a false alarm.
- Three planted errors were not flagged: a date range that misses its last day, whole orders added once per track, and seconds shown as minutes.

The checks on a result do not warn when:

- The data covers only part of the dates in the question. "Sales from 2019 to 2021" gives the sales of 2021, because the data starts in 2021.
- The result has no rows.
- Both models make the same mistake. The comparison of two SQL versions finds only mistakes that one of them makes.
- `COUNT(*)` counts order lines but the question was about orders. The same SQL is correct when the question is about lines.

The two SQL versions can also be reported as different when both are acceptable, such as the best support rep in one and all three ranked in the other. Both results are shown, and this alone does not make the confidence low.

## App without Docker

Only the database runs in Docker here. You need Python 3.12 and the packages:

```powershell
pip install -r requirements.txt
```

Start the database:

```powershell
docker compose up -d postgres
```

Then start the app:

```powershell
python -m streamlit run app/streamlit_app.py
```

Run it from the project folder, so that Streamlit finds the theme in `.streamlit/`. The light or dark theme follows the system, or the setting in the menu at the top right.

## Database for the CSV import

With this, the Import Data page of the app can store your own CSV files, and you can ask about them. It is optional, and everything else works without it. This adds two random passwords to `.env`, without showing them or changing values that are already there. It needs Python and the packages:

```powershell
python db/add_import_passwords.py
```

Give them to the database container:

```powershell
docker compose up -d --wait postgres
```

If the database already existed, create the import database and its roles. This deletes no data, and is also how to apply changed import passwords:

```powershell
docker compose exec postgres psql -U postgres -f /docker-entrypoint-initdb.d/03_imported.sql
```

Then start the app again, so that it reads the new passwords.

## Run the evaluation with your own keys

```powershell
python eval/run_eval.py
```

It scores 54 verified questions, 20 planted errors and 17 attacks, and saves `eval/reports/report.json`. The report shows the baseline from before the schema filter fix (`eval/reports/baseline.json`) next to the new run. 10 new questions in `eval/new_questions.jsonl`, not used to find that bug, are scored separately. The Evaluation page of the app shows the saved report.

It needs the database and both API keys. Replies are cached in `eval/llm_cache/`, so after a quota limit the same command continues where it stopped. Cases that a provider could not answer count as not measured. `--only lookup --limit 5` runs a small batch without saving a report.

## Feedback

Each result can be marked correct or incorrect. The mark, the question and the SQL go to `logs/feedback.jsonl`, which stays on the server. Nothing is used until someone reviews it:

```powershell
python eval/promote.py
```

It shows each marked result. After a yes, a correct one becomes an example query in the prompt (`db/examples.jsonl`) and an incorrect one becomes an eval case with the right SQL (`eval/questions.jsonl`). The same question is never added to both. Restart the app to use new examples.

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

## Credits

- **The idea and the main parts** come from Project 8 of the BASWE guide: guardrails, back-translation, the confidence score and the evaluation suite. Free services replace the paid ones.
- **My own work beyond the guide:** the eval replay without API keys, the 20 planted errors with a false alarm rate, the comparison before and after the fix with a cause for each change, the separate check with 10 new questions, and attack cases that each name the guardrail that must stop them.
- **Sample data:** the [Chinook database](https://github.com/lerocha/chinook-database) 1.4.5 by Luis Rocha, under its [MIT license](db/CHINOOK_LICENSE.md).
- **Data for the import check:** [OurAirports](https://ourairports.com/data/), by David Megginson and its contributors, released to the public domain.

## License

[MIT](LICENSE)
