"""Reusable text-heading helpers so every page's title/subtitle hierarchy
renders identically instead of each page hand-rolling markdown."""

import streamlit as st

from .theme import get_tokens


def page_title(text: str) -> None:
    tokens = get_tokens()
    st.markdown(
        f"<h1 style='color:{tokens['text_primary']}; "
        f"font-weight:700; margin-bottom:0.1rem;'>{text}</h1>",
        unsafe_allow_html=True,
    )


def page_subtitle(text: str) -> None:
    tokens = get_tokens()
    st.markdown(
        f"<p style='color:{tokens['text_secondary']}; "
        f"font-size:1.02rem; margin-top:0; margin-bottom:1.1rem;'>{text}</p>",
        unsafe_allow_html=True,
    )


def section_heading(text: str, subtext: str = "") -> None:
    tokens = get_tokens()
    st.markdown(
        f"<h3 style='color:{tokens['text_primary']}; "
        f"font-weight:600; margin-top:1.4rem; margin-bottom:0.2rem;'>{text}</h3>",
        unsafe_allow_html=True,
    )
    if subtext:
        st.markdown(
            f"<p style='color:{tokens['text_tertiary']}; "
            f"font-size:0.88rem; margin-top:0;'>{subtext}</p>",
            unsafe_allow_html=True,
        )
