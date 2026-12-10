"""InjectionLab demo app: two pages, both read only saved runs (no LLM, no API key, no Docker).

    uv run streamlit run app/streamlit_app.py

Results  the defence comparison (attack success vs task success, with 95% CIs)
Replay   one case step by step: where the poison entered and what the agent did
"""

import streamlit as st

st.set_page_config(page_title="InjectionLab", page_icon="🛡️", layout="wide")
st.navigation([
    st.Page("results.py", title="Results", icon="📊", default=True),
    st.Page("replay.py", title="Replay a case", icon="🔁"),
]).run()
