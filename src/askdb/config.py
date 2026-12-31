"""Settings: limits, timeout, model names."""
import os
from pathlib import Path

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")  # docker-compose sets the service name
DB_PORT = 5432
DB_NAME = "chinook"
DB_USER = "askdb_readonly"
IMPORT_DB_NAME = "imported"  # the user's own CSV files; made by db/init/03_imported.sql
IMPORT_DB_USER = "askdb_import_readonly"
DB_CONNECT_TIMEOUT_SECONDS = 5

# Personal data: never included in the schema, whichever table it appears in.
# The database denies the same columns to DB_USER in db/init/02_readonly_role.sql.
HIDDEN_COLUMNS = {
    "address", "postal_code", "phone", "fax", "email", "birth_date",
    "billing_address", "billing_postal_code",
}

# Rules for generated SQL. False switches a rule off.
GUARDRAILS = {
    "statement": True, "names": True, "functions": True, "personal_columns": True,
    "nesting": True, "row_limit": True, "scan": True, "timeout": True,
}
MAX_ROWS = 1000
MAX_NESTING = 3  # subqueries inside each other, not counting the outer query
MAX_SCANNED_ROWS = 1_000_000  # estimated by EXPLAIN
# With the largest files, normal joins of 4 tables need up to 2.8 million and costly ones more than 20 million.
MAX_SCANNED_ROWS_IMPORT = 5_000_000
QUERY_TIMEOUT_SECONDS = 5

MAX_NULL_SHARE = 0.5  # a result column with more empty values than this gives a warning

MULTI_QUERY = True  # a second model also writes the SQL, and the results are compared; one more LLM call

# Confidence score. The weights of missing signals are shared out over the others.
CONFIDENCE_WEIGHTS = {"back_translation": 35, "multi_query": 25, "sanity": 20, "schema_coverage": 15, "syntax": 5}
DIFFERENT_CAP = 40  # highest score when the SQL answers a different question
NOT_CHECKED_CAP = 70  # highest score when back-translation failed
LOW_CONFIDENCE = 60  # a score below this gives a warning

MAX_QUESTION_LENGTH = 500  # characters
MAX_SQL_LENGTH = 5000  # characters of SQL that the user edited
MAX_QUESTIONS_PER_DAY = 100  # all users together, by UTC day; one question makes about 4 LLM calls
MAX_QUESTIONS_PER_SESSION = 10  # within the time below, so that one user cannot use up the daily limit
SESSION_WINDOW_SECONDS = 600

# CSV import. The upload limit in .streamlit/config.toml must match MAX_IMPORT_BYTES.
MAX_IMPORT_FILES = 10
MAX_IMPORT_BYTES = 20 * 1024 * 1024  # all files together
MAX_IMPORT_ROWS = 200_000  # per file
MAX_IMPORT_COLUMNS = 100  # per file
MAX_IMPORT_FIELD_LENGTH = 10_000  # characters
MAX_IMPORT_NAME_LENGTH = 63  # bytes; PostgreSQL cuts longer names; they are part of the prompt, so never raise it
# Column names of an import that hold one of these, without underscores, are left out unless the user wants them.
PERSONAL_NAMES = (
    "address", "birth", "email", "firstname", "fullname", "iban", "lastname", "mobile", "passport", "password", "phone",
    "postalcode", "postcode", "surname", "zipcode",
)
PERSONAL_WORDS = {"dob", "fax", "ssn", "street", "zip"}  # only as a whole word: too short, or part of others
IMPORT_LOCK_TIMEOUT_SECONDS = 15  # how long an import waits for questions that still run

LOG_DIR = Path(__file__).parents[2] / "logs"  # gitignored
AUDIT_LOG = LOG_DIR / "queries.jsonl"  # every run and block
FEEDBACK_LOG = LOG_DIR / "feedback.jsonl"  # results that users marked as correct or incorrect
EVAL_REPORT = Path(__file__).parents[2] / "eval" / "reports" / "report.json"  # committed
LLM_CACHE_DIR = LOG_DIR / "llm_cache"  # used when LLM_CACHE=1 in .env; delete the folder to start fresh
HISTORY_ENTRIES = 50  # newest questions of one session
HISTORY_ROWS = 50  # result rows kept with each of them

# Functions that generated SQL may not call, in lower case.
DENIED_FUNCTIONS = {"set_config", "current_setting", "nextval", "setval", "ts_stat", "ts_rewrite"}
# Whole families: server files, sleep and process control, large objects, other databases,
# and the XML exports, which run SQL passed as text.
DENIED_FUNCTION_PREFIXES = (
    "pg_", "lo_", "dblink",
    "query_to_xml", "cursor_to_xml", "table_to_xml", "schema_to_xml", "database_to_xml",
)

# Columns whose values go in the prompt. Listed by hand so that names of people never do.
SAMPLE_COLUMNS = [
    ("customer", "country"),
    ("employee", "title"),
    ("genre", "name"),
    ("invoice", "billing_country"),
    ("media_type", "name"),
]

GROQ_MODEL = "openai/gpt-oss-120b"
GEMINI_MODEL = "gemini-3.5-flash-lite"
LLM_TIMEOUT_SECONDS = 20
LLM_RETRIES = 1  # when a reply fails validation, before trying the next provider

EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"  # runs locally; downloaded once, about 90 MB
EMBEDDING_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"  # another one could choose other tables
FILTER_TOP_TABLES = 6  # 5 lost a needed table on 1 of 20 test questions, 6 on none
