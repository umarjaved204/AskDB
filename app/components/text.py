"""Escaping for text that comes from the user, the LLM or the database."""
import re
from string import punctuation


def plain(text: str) -> str:
    """Text for st functions that read Markdown. Streamlit already shows HTML as text, but it would load
    an image from Markdown, also in a button label. An address can still become a link, except in a label."""
    return re.sub(f"([{re.escape(punctuation)}])", r"\\\1", " ".join(text.split()))
