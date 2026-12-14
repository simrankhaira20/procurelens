"""Sidebar navigation with clean labels, built on st.page_link() so the
real multipage routing/entry points are untouched -- this only relabels
and restyles the nav, it never changes what page maps to what file."""

import streamlit as st

from .theme import get_theme_name, get_tokens, toggle_theme

PAGES = [
    {"path": "app.py", "label": "Overview", "icon": ":material/home:"},
    {
        "path": "pages/1_executive_overview.py",
        "label": "Market",
        "icon": ":material/analytics:",
    },
    {
        "path": "pages/2_supplier_intelligence.py",
        "label": "Suppliers",
        "icon": ":material/factory:",
    },
    {
        "path": "pages/3_document_intelligence.py",
        "label": "Documents",
        "icon": ":material/description:",
    },
    {
        "path": "pages/4_ai_assistant.py",
        "label": "Assistant",
        "icon": ":material/smart_toy:",
    },
]


def render_sidebar(active: str) -> None:
    """active is the path key matching one of PAGES[i]['path']."""
    tokens = get_tokens()
    with st.sidebar:
        st.markdown(
            f"<div style=\"font-family:'Fraunces', Georgia, serif; font-weight:600; "
            f"font-size:1.25rem; color:{tokens['text_primary']}; margin-bottom:0.3rem;\">"
            f"ProcureLens</div>",
            unsafe_allow_html=True,
        )
        st.markdown(
            f"<div class='pl-caption' style='margin-bottom:0.9rem;'>"
            f"Supplier &amp; Procurement Intelligence</div>",
            unsafe_allow_html=True,
        )
        for page in PAGES:
            st.page_link(
                page["path"],
                label=page["label"],
                icon=page["icon"],
                disabled=(page["path"] == active),
            )
        st.markdown("<div style='margin-top:1.2rem;'></div>", unsafe_allow_html=True)
        current = get_theme_name()
        toggle_label = "Switch to dark mode" if current == "light" else "Switch to light mode"
        if st.button(toggle_label, use_container_width=True):
            toggle_theme()
            st.rerun()
