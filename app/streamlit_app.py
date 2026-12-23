"""Main page. Phase 0: hello-world query to prove the database connection works."""
import streamlit as st

from askdb.db import connect, run_sql

st.title("AskDB")
with connect() as conn:
    st.table([dict(row) for row in run_sql(conn, "SELECT artist_id, name FROM artist LIMIT 5").mappings()])
