"""Entry point: page setup, sidebar and navigation. Run: python -m streamlit run app/streamlit_app.py"""
import sys
from pathlib import Path

import streamlit as st

APP = Path(__file__).parent
sys.path.insert(0, str(APP.parent / "src"))

from askdb.config import DB_NAME  # noqa: E402  (needs the path above)
from components import database  # noqa: E402
from components.states import database_ready  # noqa: E402

st.set_page_config(page_title="AskDB", page_icon=":material/database:", layout="wide",
                   initial_sidebar_state=228)  # width in pixels
st.html(APP / "style.css")

PAGES = [
    st.Page(APP / "workspace.py", title="Query Workspace", icon=":material/terminal:", default=True),
    st.Page(APP / "schema_explorer.py", title="Schema Explorer", icon=":material/table:", url_path="schema"),
    st.Page(APP / "import_data.py", title="Import Data", icon=":material/upload_file:", url_path="import"),
    st.Page(APP / "evaluation.py", title="Evaluation", icon=":material/bar_chart:", url_path="evaluation"),
]
page = st.navigation(PAGES, position="hidden")
if page.title != "Import Data":
    st.session_state.pop("preview", None)  # the upload itself is gone too
has_import = database.refresh()


@st.dialog("About AskDB")
def about() -> None:
    st.markdown("AskDB turns a question in plain English into SQL. Guardrails check the SQL before it runs on a "
                "read-only sample database, or on CSV files that you import. The question goes to the Groq or Gemini "
                "AI service, with the names of tables and columns but never values from your files. Answers can be "
                "wrong, so check the SQL.")


with st.sidebar:
    with st.container(key="brand", horizontal=True, vertical_alignment="center", wrap=False):
        st.markdown(":blue[:material/database:]", width="content")
        with st.container(gap=None):
            st.subheader("AskDB", anchor=False)
            st.caption("Natural Language to SQL")
    for number, link in enumerate(PAGES):
        with st.container(key="nav-current" if link.title == page.title else f"nav-{number}"):
            st.page_link(link)
    with st.container(key="database"):
        st.caption("Database")
        if has_import:
            st.radio("Database", list(database.NAMES), format_func=database.NAMES.get, key="chosen_database",
                     label_visibility="collapsed", on_change=database.clear_result)
        else:
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center",
                              wrap=False):
                st.markdown(":material/database: Chinook", width="content")
                if database_ready():
                    st.badge("Ready", color="green")
                else:
                    st.badge("Offline", color="red")
        st.caption(f"PostgreSQL • {'Sample Database' if database.chosen() == DB_NAME else 'CSV files'}")
    with st.container(key="foot"):
        st.link_button("Source Code", "https://github.com/umarjaved204/AskDB", icon=":material/code:", type="tertiary")
        if st.button("About AskDB", icon=":material/info:", type="tertiary"):
            about()

page.run()
