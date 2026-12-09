"""Card-style content blocks: section headers, insight callouts, the
methodology/caveat disclosure, and empty/error/loading states. These
only format and lay out values/text already produced elsewhere -- no
new metrics or copy claims are introduced here."""

import streamlit as st

from .theme import get_tokens


def card_header(title: str, meta: str = "") -> None:
    tokens = get_tokens()
    meta_html = (
        f"<span class='pl-caption' style='margin-left:8px;'>{meta}</span>"
        if meta
        else ""
    )
    st.markdown(
        f"<div style='font-weight:600; font-size:1.0rem; "
        f"color:{tokens['text_primary']};'>{title}{meta_html}</div>",
        unsafe_allow_html=True,
    )


def insight_callout(text: str, tone: str = "neutral") -> None:
    """tone: neutral | positive | caution. Purely a visual treatment --
    callers decide the tone based on data they already computed."""
    tokens = get_tokens()
    tone_colors = {
        "neutral": tokens["accent"],
        "positive": tokens["success"],
        "caution": tokens["warning"],
    }
    border_color = tone_colors.get(tone, tokens["accent"])
    st.markdown(
        f"<div class='pl-card' style='border-left:3px solid {border_color};'>"
        f"<span style='color:{tokens['text_primary']};'>{text}</span></div>",
        unsafe_allow_html=True,
    )


def methodology_disclosure(caveats: list, title: str = "Methodology & scope") -> None:
    """Renders an expander containing every caveat passed in verbatim --
    never summarizes or drops a caveat, since these carry the dataset's
    scope/definition disclosures that must remain intact."""
    with st.expander(title, expanded=False):
        for caveat in caveats:
            st.markdown(f"- {caveat}")


def empty_state(message: str, icon: str = ":material/search_off:") -> None:
    st.info(message, icon=icon)


def error_state(message: str, icon: str = ":material/error:") -> None:
    st.error(message, icon=icon)


def loading_state(message: str = "Loading...") -> None:
    st.caption(message)
