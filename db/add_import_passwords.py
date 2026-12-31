"""Add the two passwords of the CSV import to .env: python db/add_import_passwords.py"""
import secrets
from pathlib import Path

from dotenv import dotenv_values, set_key

ENV_FILE = Path(__file__).parents[1] / ".env"
NAMES = ("IMPORT_WRITER_DB_PASSWORD", "IMPORT_READONLY_DB_PASSWORD")


def add_passwords(env_file: Path) -> list[str]:
    """Fill in the empty ones and return their names. A value that is already there stays."""
    values = dotenv_values(env_file, interpolate=False)
    added = [name for name in NAMES if not values.get(name)]
    for name in added:
        set_key(env_file, name, secrets.token_urlsafe(32), quote_mode="never")
    return added


if __name__ == "__main__":
    if not ENV_FILE.exists():
        raise SystemExit("There is no .env yet. Copy .env.example to .env first.")
    print(f"Added to .env: {', '.join(add_passwords(ENV_FILE)) or 'nothing, both are already set'}")
