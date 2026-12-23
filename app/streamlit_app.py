"""Main page. Stage 0: hello-world query to prove the database opens read-only."""
import sqlite3
from pathlib import Path

import streamlit as st

DB = Path(__file__).resolve().parents[1] / "data" / "chinook.sqlite"

st.title("AskDB")
conn = sqlite3.connect(f"{DB.as_uri()}?mode=ro", uri=True)
st.table(conn.execute("SELECT ArtistId, Name FROM Artist LIMIT 5").fetchall())
conn.close()
