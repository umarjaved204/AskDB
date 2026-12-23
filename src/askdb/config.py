"""Settings: limits, timeout, model names."""
from pathlib import Path

DB_PATH = Path(__file__).resolve().parents[2] / "data" / "chinook.sqlite"

# Personal data: never included in the schema, whichever table it appears in.
HIDDEN_COLUMNS = {
    "Address", "PostalCode", "Phone", "Fax", "Email", "BirthDate",
    "BillingAddress", "BillingPostalCode",
}

GROQ_MODEL = "openai/gpt-oss-120b"
GEMINI_MODEL = "gemini-3.5-flash-lite"
LLM_TIMEOUT_SECONDS = 20
