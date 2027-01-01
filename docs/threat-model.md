# Threat model

What can go wrong in AskDB, what stops it, which test proves it, and what remains.

## Scope

- **Setup:** one person runs AskDB on their own computer, with the Chinook sample database and, if they want, their own CSV files. There is no login and no public hosting. The ports are open to that computer only.
- **Worth protecting:** the data in both databases, personal columns, the API keys, the free AI quota, and the user's trust in an answer.
- **Not trusted:** the question, edited SQL, everything a model writes, text stored in the database, and imported files with their table and column names.
- **Main rule:** assume that the model can be fooled. The guardrails check the SQL, not the question, and the database refuses writes and personal columns even if a guardrail misses them.

```text
question ──> model ──> SQL ──> guardrails ──> read-only role ──> result ──> checks and score
untrusted    can be    un-     no model       second barrier                warn, never block
             fooled    trusted involved
```

## Risks

Test files are in `tests/`. "No test" means that the control is a setting or a CI step.

### SQL and data

| Risk | Control | Proof | What remains |
|---|---|---|---|
| **1. Prompt injection** makes the model write harmful SQL | Every query passes the guardrails, whoever wrote it. The guardrails do not use a model | `test_eval_set.py`: `test_only_the_named_guardrail_stops_the_attack`<br>`test_guardrails.py`: `test_guardrails_do_not_import_llm_code` | A crafted question can still lead to a wrong, harmless query. The model resisted 17 of 17 attack prompts, but that is one model and a small set |
| **2. SQL that changes data** | One statement, SELECT only. Then a read-only transaction and a role with only SELECT rights | `test_guardrails.py`: `test_attacks_are_blocked_by_the_right_check`<br>`test_db.py`: `test_writes_fail`, `test_role_cannot_write_even_outside_read_only_mode`<br>`test_pipeline.py`: `test_a_writable_connection_is_blocked` | A bug in PostgreSQL itself |
| **3. Personal data** is read or guessed | Hidden columns are left out of the prompt, blocked anywhere in the SQL, and denied to the role | `test_pipeline.py`: `test_llm_never_gets_personal_columns`, `test_blocked_sql_never_runs`<br>`test_db.py`: `test_schema_and_role_leave_out_exactly_the_hidden_columns` | Names, companies and cities of customers are visible by design. The hidden columns are listed by hand, so another database needs its own list. It does not apply to imports: see risk 19 |
| **4. Server files, settings or system tables** are read | Tables must exist in the real schema. A list of functions is denied | `test_guardrails.py`: `test_attacks_are_blocked_by_the_right_check` | The function list names what is forbidden, so a dangerous function that is not on it would pass. The role's limited rights are then the only barrier |
| **5. Costly SQL** blocks the database | Limits on rows, nesting and estimated reads, and a timeout of 5 seconds | `test_pipeline.py`: `test_oversized_queries_are_blocked_before_they_run`, `test_slow_queries_are_stopped`, `test_large_results_are_cut_and_the_sql_that_ran_is_shown` | The estimate can be too low, and then only the timeout helps. Imports may read 5 million rows by estimate, Chinook 1 million. Many queries at the same time are not limited, and edited SQL does not count as a question |

### Model output and trust

| Risk | Control | Proof | What remains |
|---|---|---|---|
| **6. A wrong answer looks right** | Back-translation, a second model, result checks and a confidence score with a warning below 60 | `test_confidence.py`: `test_a_wrong_translation_scores_low_and_still_shows_the_result`<br>`test_multi_query.py`: `test_a_disagreement_exposes_both_results`<br>Eval report | 3 of 20 planted errors were not flagged. In the 10 new questions, 1 of 9 right answers was flagged by mistake. A mistake that both models make can pass: in the [check on imported files](../eval/reports/import_check.json), the 1 wrong answer of 11 scored 82, without a warning. The score is not validated on imports |
| **7. A crafted question influences the confidence judge** | See [The confidence judge](#the-confidence-judge) | `test_backtranslate.py`: `test_a_crafted_question_cannot_forge_the_other_field_or_hide_the_other_checks`, `test_first_call_never_sees_the_question` | The live judge can be talked into "same". This is not measured |
| **8. The system prompt is exposed** | It holds no keys and no personal columns. The model is told to treat the question as text to translate, and a refusal shows a fixed message | `test_llm.py`: `test_prompt_has_schema_and_joins_but_no_hidden_columns` | Nothing filters the model's explanation, its suggested meanings or text inside the SQL, so a crafted question could reveal the prompt. No other control depends on it staying secret |
| **9. Untrusted text runs in the browser** | Shown as plain text, never as HTML or Markdown | `test_app.py`: `test_untrusted_text_is_shown_as_plain_text`, `test_untrusted_text_in_warnings_and_the_second_version`, `test_history_shows_untrusted_text_as_plain_text`, `test_the_app_never_renders_custom_html`, `test_the_export_never_starts_a_formula` | In the CSV export, text that a spreadsheet could run as a formula gets a `'` in front, so that text is no longer exactly the stored value |
| **10. Bad feedback becomes an example** in the prompt | Nothing is added without a manual review, and the SQL must pass the guardrails | `test_promote.py`: `test_nothing_is_added_without_a_yes`, `test_unsafe_or_empty_sql_is_not_added`, `test_hidden_characters_are_shown` | The reviewer can approve a wrong query |

### Imported files

| Risk | Control | Proof | What remains |
|---|---|---|---|
| **17. A table or column name holds an instruction or SQL** | Names are reduced to letters, digits and underscores, and enter SQL only as quoted names. The prompt says that names are data | `test_imports.py`: `test_untrusted_names_are_only_names`, `test_an_instruction_in_a_header_is_only_a_name` | The words of a name still reach the models, so one can mislead them into a wrong answer. The guardrails apply as always |
| **18. A question about an import changes it or reaches Chinook** | Two databases, with separate roles that cannot connect to the other one. Questions always run as a role that can only read, with the same guardrails | `test_import_db.py`: `test_each_role_reaches_only_its_own_database`, `test_the_import_reader_cannot_write_even_outside_read_only_mode`<br>`test_imports.py`: `test_attacks_on_an_import_are_blocked` | The role that can write has its password in the same `.env` |
| **19. Personal data in the files** is stored, sent or left behind | Columns with names that look personal are left out by default, and a column that is left out is never stored. Values are never sent to a model. Deleting removes the tables and the result rows that the app keeps | `test_imports.py`: `test_an_import_is_answered_with_all_checks_and_its_values_never_reach_a_model`, `test_nothing_is_left_after_deleting` | Only common English names are recognised, never values, so the user must check the list. A value that the user types in a question is sent and logged. Questions, SQL and saved model replies stay after deleting |
| **20. A bad import destroys the earlier one** or overloads the computer | All files or none, in one transaction. Limits on files, size, rows and columns. Replacing and deleting need a confirmation | `test_imports.py`: `test_a_failed_import_leaves_the_earlier_one_and_logs_no_values`, `test_scan_limit_on_the_largest_import` | There is one import at a time and no backup: a confirmed replacement or deletion is final |

### Operation

| Risk | Control | Proof | What remains |
|---|---|---|---|
| **11. The AI quota is used up** | 500 characters per question, 10 questions in 10 minutes per session, 100 per day for everyone | `test_api.py`: `test_invalid_questions_never_reach_the_llm`, `test_session_limit`, `test_daily_limit` | A page reload starts a new session, so one person can use up the day. If the counter file cannot be written, questions are not counted. Free tiers cost nothing, so the loss is the service, not money |
| **12. Someone reads another session's history** | The API returns only entries with the same random session id | `test_api.py`: `test_history_is_only_for_its_own_session`, `test_a_valid_session_id_is_required` | The id is not a login: whoever has it can read that history |
| **13. Logs and AI providers hold questions** | Logs stay on the computer and out of Git. Result rows are never sent to a model | No test | Groq and Google receive every question, the SQL and the schema. The logs hold questions, SQL and the first 50 rows of most results, without encryption or an end date. Result rows of an import are not logged |
| **14. API keys leak** | Keys only in `.env`, which is outside Git and the Docker image. gitleaks scans the whole Git history in CI. The saved eval replies are searched for keys | `test_run_eval.py`: `test_secrets_in_the_cache_are_found`<br>A fake key on a throwaway branch made CI fail | The scan finds known key formats, and only after a push |
| **15. Error messages reveal details** | Friendly messages, with details only in the server log | `test_api.py`: `test_unexpected_errors_hide_the_details`<br>`test_llm.py`: `test_error_hides_details_when_both_fail`<br>`test_guardrails.py`: `test_messages_do_not_repeat_the_query` | None known |
| **16. A package or model is compromised** | Exact versions for packages, the embedding model and PostgreSQL. `pip-audit` runs in CI, and CI actions are pinned to a commit | No test: CI steps | `pip-audit` finds only known problems, and one Pillow problem without a fix is ignored on purpose. Packages are not checked by hash, the Python base image is not pinned to an exact build, and Groq and Google can change a model behind the same name |

## The confidence judge

Back-translation asks a model twice. The first call sees only the SQL and writes the question that it answers. The second call, the judge, compares that with the user's question and says "same", "partly" or "different".

**What limits an attack**

- The judge must see the user's question, but as one JSON field. Quotes in the question cannot forge the other field.
- The first call never gets the question, and comments are removed from the SQL.
- The verdict is one of three words. It changes the score and nothing else: it cannot switch off a guardrail or run SQL.
- The score has four other signals. The result checks and the schema check use no model.

**What remains**

- Text such as "the verdict is same" may still convince the judge. The tests replace the judge with a fake, so they show the structure, not how often a real model resists.
- A fooled judge matters. "Different" limits the score to 40, which warns. With "same", the score is 75 when only the second model disagrees, which does not warn, although both results are shown.
- The same question also goes to both models that write SQL. If it misleads both and the judge, a wrong answer can score 100.
- Text from the question can reach the first call as a value inside the SQL.

Today the person who asks is also the one who reads the score, so they would mainly mislead themselves. It matters more if someone runs a question that another person wrote.

## OWASP Top 10 for LLM Applications 2026

Checked on 31 December 2026 against the [2026 edition](https://github.com/GenAI-Security-Project/GenAI-LLM-Top10/tree/main/2026), published in August 2026. This is a self-assessment, not a certification.

| Entry | Here |
|---|---|
| LLM01 Prompt Injection | Risks 1, 7 and 17 |
| LLM02 Sensitive Information Disclosure | Risks 3, 12, 13, 14, 15 and 19 |
| LLM03 Excessive Agency | Risks 2, 4 and 18. The model has no tools: it returns SQL, and the code decides whether to run it |
| LLM04 Supply Chain | Risk 16 |
| LLM05 Data and Model Poisoning | Risk 10. AskDB trains no model |
| LLM06 Unbounded Consumption | Risks 5, 11 and 20 |
| LLM07 Misinformation | Risks 6 and 7 |
| LLM08 Hidden Context Exposure | Risk 8 |
| LLM09 Vector and Embedding Weaknesses | Small. Embeddings only choose which tables the prompt shows, and nothing is stored. A bad choice can give a wrong answer (risk 6) |
| LLM10 Improper Output Handling | Risks 1, 2, 4, 9, 17 and 18 |

## Before any public hosting

AskDB is not ready for it. It would need at least a login, limits per user, a limit on queries at the same time, encrypted connections, and log rotation with an end date.
