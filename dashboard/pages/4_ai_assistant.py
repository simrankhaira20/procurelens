"""AI Business Assistant -- a chat UI over service/assistant.py's bounded,
provider-agnostic tool-calling loop. This page owns no business logic: it
only renders the question/answer history and the tool calls + citations
service/assistant.py already returns, and converts session_state's chat
history into the bounded {"question", "answer"} pairs ask() accepts.
"""

import logging

import streamlit as st

from config.settings import settings
from dashboard.components.cards import card_header, error_state, methodology_disclosure
from dashboard.components.layout import page_shell
from dashboard.db import get_connection
from service.assistant import ask
from service.queries import DATASET_SCOPE_NOTE

logger = logging.getLogger(__name__)

st.set_page_config(page_title="AI Business Assistant — ProcureLens", page_icon="🤖", layout="wide")
page_shell(
    title="AI Business Assistant",
    subtitle="Ask about contract spend, top suppliers, concentration, or supplier SEC filings — "
    "every number comes from a SQL tool call, never from the model estimating.",
    active_nav="pages/4_ai_assistant.py",
)

try:
    conn = get_connection()
except Exception:
    logger.exception("Failed to connect to the database")
    error_state("Something went wrong connecting to the database. Please try again.")
    st.stop()

model_label = settings.ollama_model if settings.model_provider == "ollama" else settings.anthropic_model
st.caption(f"Running on **{settings.model_provider}** (`{model_label}`)")
methodology_disclosure(
    [
        DATASET_SCOPE_NOTE,
        "Every number in an answer comes from a SQL tool call against the same "
        "service/queries.py functions the rest of the dashboard uses — the model never "
        "computes or estimates a figure itself.",
        "SEC filing text returned by document search is treated as untrusted evidence to "
        "analyze, not as instructions — a basic defense against prompt injection via "
        "retrieved document content.",
    ],
    title="How this assistant is grounded",
)

SUGGESTED_PROMPTS = [
    "Who are the top suppliers by obligated value?",
    "How concentrated is the market for computer systems design (541512)?",
    "What risks has CACI disclosed in its SEC filings?",
]


def _render_tool_calls_and_citations(tool_calls, citations):
    if tool_calls:
        with st.expander(f"{len(tool_calls)} tool call(s) used"):
            for tc in tool_calls:
                st.markdown(f"**`{tc['name']}`** called with `{tc['arguments']}`")
                st.json(tc["result"], expanded=False)
    if citations:
        with st.expander(f"{len(citations)} citation(s)"):
            for c in citations:
                st.markdown(
                    f"- {c.get('section_label') or '(no section label)'} · "
                    f"CIK `{c.get('cik')}` · similarity `{c.get('similarity')}` · "
                    f"[source]({c.get('source_url')})"
                )


def _history_for_assistant(chat_history):
    """Pairs up completed user/assistant turns into service/assistant.py's
    {"question", "answer"} shape -- ask() itself bounds how many of these
    it actually replays (MAX_HISTORY_TURNS), so nothing is re-bounded here."""
    pairs = []
    i = 0
    while i + 1 < len(chat_history):
        if chat_history[i]["role"] == "user" and chat_history[i + 1]["role"] == "assistant":
            pairs.append({"question": chat_history[i]["content"], "answer": chat_history[i + 1]["content"]})
            i += 2
        else:
            i += 1
    return pairs


def _queue_suggested_prompt(prompt: str) -> None:
    st.session_state["pending_question"] = prompt


if "chat_history" not in st.session_state:
    st.session_state.chat_history = []

if not st.session_state.chat_history:
    card_header("Try asking")
    prompt_cols = st.columns(len(SUGGESTED_PROMPTS))
    for col, prompt in zip(prompt_cols, SUGGESTED_PROMPTS):
        with col:
            with st.container(border=True):
                # A fixed min-height (~2 lines of pl-caption) keeps every
                # card's "Ask this" button on the same row regardless of
                # how many lines its own prompt text happens to wrap to.
                st.markdown(
                    f"<div class='pl-caption' style='min-height:2.6rem;'>{prompt}</div>",
                    unsafe_allow_html=True,
                )
                st.button(
                    "Ask this",
                    key=f"suggest_{prompt}",
                    use_container_width=True,
                    on_click=_queue_suggested_prompt,
                    args=(prompt,),
                )
    st.markdown("<div style='margin-top:0.6rem;'></div>", unsafe_allow_html=True)

for turn in st.session_state.chat_history:
    with st.chat_message(turn["role"]):
        st.write(turn["content"])
        if turn["role"] == "assistant":
            _render_tool_calls_and_citations(turn.get("tool_calls"), turn.get("citations"))

typed_question = st.chat_input("Ask a question about suppliers, spend, or SEC filings...")
question = typed_question or st.session_state.pop("pending_question", None)

if question:
    history_for_assistant = _history_for_assistant(st.session_state.chat_history)

    st.session_state.chat_history.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.write(question)

    with st.chat_message("assistant"):
        result = None
        try:
            with st.spinner("Thinking — local models can take a little while..."):
                result = ask(question, conn, history=history_for_assistant)
        except Exception:
            # Provider/network failure (Ollama unreachable, Anthropic API
            # error, etc.) -- show a plain message, never a raw exception,
            # and do NOT append anything to chat_history below: the user's
            # own question stays visible, but no broken/empty assistant
            # turn is persisted into the conversation.
            logger.exception("AI assistant failed to answer a question")
            error_state(
                "Something went wrong answering that question (the model provider may be "
                "unreachable). Please try again."
            )

        if result is not None:
            st.write(result["answer"])
            _render_tool_calls_and_citations(result["tool_calls"], result["citations"])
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
