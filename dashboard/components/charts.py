"""Plotly-based chart helpers. Horizontal bars are the preferred chart
form across the dashboard (easier to read long supplier/agency names
than vertical bars or native st.bar_chart). These only render data a
query function already returned -- no aggregation or metric logic lives
here. Value labels and hover text reuse dashboard/components/formatting.py
so a number is never displayed differently in a chart than in a table.

Callers must pre-sort `data` into the desired top-to-bottom reading
order (e.g. largest-obligated-value first for a ranking, or ascending
fiscal year for a timeline) -- the chart always renders row 0 at the
top, it never re-sorts or re-ranks on its own.
"""

from typing import Optional

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .formatting import format_currency_compact, format_integer
from .theme import get_tokens


def horizontal_bar_chart(
    data: pd.DataFrame,
    category_field: str,
    value_field: str,
    category_title: str = "",
    value_title: str = "",
    hover_fields: Optional[list] = None,
    height: Optional[int] = None,
    value_is_currency: bool = True,
) -> None:
    """Renders a horizontal bar chart via st.plotly_chart(). `data` must
    already contain the exact values to display, pre-sorted top-to-bottom."""
    if data is None or data.empty:
        st.info("No data available to chart.", icon=":material/bar_chart:")
        return

    tokens = get_tokens()
    formatter = format_currency_compact if value_is_currency else format_integer
    chart_height = height or max(240, 40 * len(data))

    hover_text = []
    for _, row in data.iterrows():
        lines = [
            f"<b>{row[category_field]}</b>",
            f"{value_title or value_field}: {formatter(row[value_field])}",
        ]
        for field in hover_fields or []:
            if field in (category_field, value_field):
                continue
            label = field.replace("_", " ").title()
            value = row[field]
            lines.append(f"{label}: {format_integer(value) if isinstance(value, (int, float)) else value}")
        hover_text.append("<br>".join(lines))

    fig = go.Figure(
        go.Bar(
            x=data[value_field],
            y=data[category_field],
            orientation="h",
            marker=dict(
                color=data[value_field],
                colorscale=[[0, tokens["accent_hover"]], [1, tokens["accent"]]],
                line=dict(width=0),
            ),
            text=[formatter(v) for v in data[value_field]],
            textposition="outside",
            textfont=dict(color=tokens["text_secondary"], size=12),
            cliponaxis=False,
            hovertext=hover_text,
            hoverinfo="text",
            hoverlabel=dict(
                bgcolor=tokens["bg_tertiary"],
                bordercolor=tokens["border"],
                font=dict(color=tokens["text_primary"], size=13),
            ),
        )
    )
    fig.update_layout(
        height=chart_height,
        margin=dict(l=0, r=36, t=8, b=36),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter, -apple-system, sans-serif", color=tokens["text_secondary"], size=12),
        xaxis=dict(
            title=value_title or value_field,
            showgrid=True,
            gridcolor=tokens["chart_grid"],
            zeroline=False,
            color=tokens["text_secondary"],
        ),
        yaxis=dict(
            title=category_title or category_field,
            autorange="reversed",
            showgrid=False,
            color=tokens["text_secondary"],
        ),
        showlegend=False,
        bargap=0.3,
    )
    st.plotly_chart(fig, use_container_width=True, config={"displayModeBar": False})
