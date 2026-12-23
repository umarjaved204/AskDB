"""Settings: limits, timeout, model names."""

DB_HOST = "127.0.0.1"
DB_PORT = 5432
DB_NAME = "chinook"
DB_USER = "askdb_readonly"
DB_CONNECT_TIMEOUT_SECONDS = 5

# Personal data: never included in the schema, whichever table it appears in.
# The database denies the same columns to DB_USER in db/init/02_readonly_role.sql.
HIDDEN_COLUMNS = {
    "address", "postal_code", "phone", "fax", "email", "birth_date",
    "billing_address", "billing_postal_code",
}

GROQ_MODEL = "openai/gpt-oss-120b"
GEMINI_MODEL = "gemini-3.5-flash-lite"
LLM_TIMEOUT_SECONDS = 20
