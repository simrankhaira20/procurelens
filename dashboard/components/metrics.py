"""KPI card helpers built on st.metric() inside a bordered container --
not fully custom HTML, so Streamlit keeps handling accessibility/semantics
for the metric itself; we only add the card framing and exact-value help text."""

from typing import Optional, Sequence

import streamlit as st


def kpi_card(label: str, value: str, help_text: Optional[str] = None, delta: Optional[str] = None) -> None:
    with st.container(border=True):
        st.metric(label=label, value=value, delta=delta, help=help_text)


def kpi_row(items: Sequence[dict]) -> None:
    """items: list of dicts with keys label, value, optional help_text/delta."""
    columns = st.columns(len(items))
    for column, item in zip(columns, items):
        with column:
            kpi_card(
                label=item["label"],
                value=item["value"],
                help_text=item.get("help_text"),
                delta=item.get("delta"),
            )
