"""Groq client with Gemini fallback. Replies are validated against a pydantic model."""
import hashlib
import json
import logging
import os
from pathlib import Path

import groq
import instructor
from dotenv import load_dotenv
from google import genai
from pydantic import BaseModel

from askdb.config import GEMINI_MODEL, GROQ_MODEL, LLM_CACHE_DIR, LLM_RETRIES, LLM_TIMEOUT_SECONDS

load_dotenv()
log = logging.getLogger(__name__)


class LLMError(Exception):
    """No provider returned an answer. The message is safe to show in the UI."""


def ask_groq[T: BaseModel](system: str, question: str, reply_type: type[T]) -> T:
    # The client does not retry: falling back to Gemini is faster than waiting out a rate limit.
    client = instructor.from_groq(groq.Groq(timeout=LLM_TIMEOUT_SECONDS, max_retries=0))
    return client.chat.completions.create(
        model=GROQ_MODEL,
        temperature=0,
        max_retries=LLM_RETRIES,
        response_model=reply_type,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": question},
        ],
    )


def ask_gemini[T: BaseModel](system: str, question: str, reply_type: type[T]) -> T:
    client = instructor.from_genai(genai.Client(
        api_key=os.getenv("GEMINI_API_KEY"),
        http_options={"timeout": LLM_TIMEOUT_SECONDS * 1000},  # milliseconds
    ))
    return client.chat.completions.create(
        model=GEMINI_MODEL,
        temperature=0,
        max_retries=LLM_RETRIES,
        response_model=reply_type,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": question},
        ],
    )


def _cache_file(ask, system: str, question: str, reply_type: type[BaseModel]) -> Path:
    key = json.dumps([ask.__name__, GROQ_MODEL, GEMINI_MODEL, system, question, reply_type.model_json_schema()])
    return LLM_CACHE_DIR / f"{hashlib.sha256(key.encode()).hexdigest()}.json"


def _ask_cached[T: BaseModel](ask, system: str, question: str, reply_type: type[T]) -> T:
    """Reuse the reply to an identical request. Any change to the prompt, models or reply fields asks again."""
    if os.getenv("LLM_CACHE") != "1":
        return ask(system, question, reply_type)
    file = _cache_file(ask, system, question, reply_type)
    try:
        return reply_type.model_validate_json(file.read_bytes())
    except (OSError, ValueError):  # not cached yet, or a damaged file
        reply = ask(system, question, reply_type)
    try:
        LLM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        file.write_text(reply.model_dump_json(), encoding="utf-8")
    except OSError:
        log.exception("Could not write the LLM cache")
    return reply


def ask_llm[T: BaseModel](system: str, question: str, reply_type: type[T], skip: str = "") -> T:
    """Return a valid reply from the first provider that gives one. Skip names the provider not to ask."""
    for ask in (ask_groq, ask_gemini):
        if ask.__name__ == skip:
            continue
        try:
            reply = _ask_cached(ask, system, question, reply_type)
            reply._provider = ask.__name__
            return reply
        except Exception:  # any provider failure means: try the next one
            log.exception("%s failed", ask.__name__)
    raise LLMError("The AI service is unavailable right now. Please try again in a minute.")


if __name__ == "__main__":  # live check of both keys: python -m askdb.llm
    from askdb.db import connect
    from askdb.generate import SQLReply
    from askdb.prompts import build_system_prompt
    from askdb.schema import get_foreign_keys, get_sample_values, get_schema

    with connect() as conn:
        prompt = build_system_prompt(get_schema(conn), get_foreign_keys(conn), get_sample_values(conn))
    for ask in (ask_groq, ask_gemini):
        try:
            print(f"{ask.__name__}: OK\n{ask(prompt, 'How many tracks are there?', SQLReply)}\n")
        except Exception as error:
            print(f"{ask.__name__}: FAILED\n{type(error).__name__}: {error}\n")
