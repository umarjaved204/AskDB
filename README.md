# AskDB

Ask a question in plain English. An LLM writes the SQL. Guardrails check it before it runs on a read-only database.

Work in progress. See [PLAN.md](PLAN.md).

Sample data: [Chinook database](https://github.com/lerocha/chinook-database) v1.4.5.

## Known limits

The checks on a result do not warn when:

- The data covers only part of the dates in the question. "Sales from 2019 to 2021" gives the sales of 2021, because the data starts in 2021.
- The result has no rows.
- `COUNT(*)` counts order lines but the question was about orders. The same SQL is correct when the question is about lines.
