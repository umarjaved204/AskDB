"""Groq client with Gemini fallback."""
import logging
import os
import re

import groq
from dotenv import load_dotenv
from google import genai

from askdb.config import GEMINI_MODEL, GROQ_MODEL, LLM_TIMEOUT_SECONDS

load_dotenv()
log = logging.getLogger(__name__)


class LLMError(Exception):
    """No provider returned an answer. The message is safe to show in the UI."""


def ask_groq(system: str, question: str) -> str | None:
    # No retries: falling back to Gemini is faster than waiting out a rate limit.
    client = groq.Groq(timeout=LLM_TIMEOUT_SECONDS, max_retries=0)
    reply = client.chat.completions.create(
        model=GROQ_MODEL,
        temperature=0,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": question},
        ],
    )
    return reply.choices[0].message.content


def ask_gemini(system: str, question: str) -> str | None:
    client = genai.Client(
        api_key=os.getenv("GEMINI_API_KEY"),
        http_options={"timeout": LLM_TIMEOUT_SECONDS * 1000},  # milliseconds
    )
    reply = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=question,
        config={"system_instruction": system, "temperature": 0},
    )
    return reply.text


def clean_sql(reply: str | None) -> str:
    """Return the SQL without the markdown fence models sometimes add."""
    text = reply or ""
    fenced = re.search(r"```(?:postgresql|postgres|sql)?(.*?)```", text, re.DOTALL | re.IGNORECASE)
    return (fenced[1] if fenced else text).strip()


def generate_sql(system: str, question: str) -> str:
    """Return unchecked SQL from the first provider that answers."""
    for ask in (ask_groq, ask_gemini):
        try:
            if sql := clean_sql(ask(system, question)):
                return sql
            log.warning("%s returned an empty reply", ask.__name__)
        except Exception:  # any provider failure means: try the next one
            log.exception("%s failed", ask.__name__)
    raise LLMError("The AI service is unavailable right now. Please try again in a minute.")


if __name__ == "__main__":  # live check of both keys: python -m askdb.llm
    from askdb.db import connect
    from askdb.prompts import build_system_prompt
    from askdb.schema import get_foreign_keys, get_sample_values, get_schema

    with connect() as conn:
        prompt = build_system_prompt(get_schema(conn), get_foreign_keys(conn), get_sample_values(conn))
    for ask in (ask_groq, ask_gemini):
        try:
            print(f"{ask.__name__}: OK\n{clean_sql(ask(prompt, 'How many tracks are there?'))}\n")
        except Exception as error:
            print(f"{ask.__name__}: FAILED\n{type(error).__name__}: {error}\n")
