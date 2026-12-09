"""Small colored pill labels for concentration bands and AI-answer fact
classes. Pure presentation over values/classifications already computed
in service/queries.py or service/assistant.py -- never recomputes them."""

import streamlit as st

from .theme import get_tokens

# Concentration bands per service/queries.py HHI thresholds: <1500 / 1500-2500 / >2500
_CONCENTRATION_BAND_KEYS = {
    "low": ("success", "Low concentration"),
    "moderate": ("warning", "Moderate concentration"),
    "high": ("danger", "High concentration"),
}


def concentration_badge(band: str) -> None:
    """band must already be classified by the caller (e.g. from HHI
    thresholds in service/queries.py) -- this never classifies on its own."""
    tokens = get_tokens()
    color_key, label = _CONCENTRATION_BAND_KEYS.get(
        band.lower(), ("accent", band)
    )
    color = tokens.get(color_key, tokens["accent"])
    st.markdown(
        f"<span class='pl-badge' style='background-color:{color}22; "
        f"color:{color};'>{label}</span>",
        unsafe_allow_html=True,
    )


def fact_class_badge(fact_class: str) -> None:
    """fact_class is whatever label the fact-extraction pipeline already
    assigned (e.g. 'extracted', 'cited', 'uncertain') -- displayed as-is."""
    tokens = get_tokens()
    st.markdown(
        f"<span class='pl-badge' style='background-color:{tokens['bg_tertiary']}; "
        f"color:{tokens['text_secondary']};'>{fact_class}</span>",
        unsafe_allow_html=True,
    )
