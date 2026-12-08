"""AI Business Assistant -- a chat UI over service/assistant.py's bounded,
provider-agnostic tool-calling loop. This page owns no business logic: it
only renders the question/answer history and the tool calls + citations
service/assistant.py already returns.
"""

import streamlit as st

from config.settings import settings
from dashboard.db import get_connection
from service.assistant import ask

st.set_page_config(page_title="AI Business Assistant — ProcureLens", page_icon="🤖", layout="wide")
conn = get_connection()

st.title("AI Business Assistant")
st.caption(
    f"Running on **{settings.model_provider}**"
    + (f" (`{settings.ollama_model}`)" if settings.model_provider == "ollama" else f" (`{settings.anthropic_model}`)")
    + " — ask about contract spend, top suppliers, concentration, or supplier SEC filings. "
    "Every number comes from a SQL tool call, never from the model estimating."
)

if "chat_history" not in st.session_state:
    st.session_state.chat_history = []

for turn in st.session_state.chat_history:
    with st.chat_message(turn["role"]):
        st.write(turn["content"])
        if turn["role"] == "assistant" and turn.get("tool_calls"):
            with st.expander(f"{len(turn['tool_calls'])} tool call(s) used"):
                for tc in turn["tool_calls"]:
                    st.markdown(f"**`{tc['name']}`** called with `{tc['arguments']}`")
                    st.json(tc["result"], expanded=False)
        if turn["role"] == "assistant" and turn.get("citations"):
            with st.expander(f"{len(turn['citations'])} citation(s)"):
                for c in turn["citations"]:
                    st.markdown(
                        f"- {c.get('section_label') or '(no section label)'} · "
                        f"CIK `{c.get('cik')}` · similarity `{c.get('similarity')}` · "
                        f"[source]({c.get('source_url')})"
                    )

question = st.chat_input("Ask a question about suppliers, spend, or SEC filings...")

if question:
    st.session_state.chat_history.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.write(question)

    with st.chat_message("assistant"):
        with st.spinner("Thinking — local models can take a little while..."):
            result = ask(question, conn)
        st.write(result["answer"])
        if result["tool_calls"]:
            with st.expander(f"{len(result['tool_calls'])} tool call(s) used"):
                for tc in result["tool_calls"]:
                    st.markdown(f"**`{tc['name']}`** called with `{tc['arguments']}`")
                    st.json(tc["result"], expanded=False)
        if result["citations"]:
            with st.expander(f"{len(result['citations'])} citation(s)"):
                for c in result["citations"]:
                    st.markdown(
                        f"- {c.get('section_label') or '(no section label)'} · "
                        f"CIK `{c.get('cik')}` · similarity `{c.get('similarity')}` · "
                        f"[source]({c.get('source_url')})"
                    )

    st.session_state.chat_history.append(
        {
            "role": "assistant",
            "content": result["answer"],
            "tool_calls": result["tool_calls"],
            "citations": result["citations"],
        }
    )

if st.session_state.chat_history:
    st.button("Clear conversation", on_click=lambda: st.session_state.chat_history.clear())
