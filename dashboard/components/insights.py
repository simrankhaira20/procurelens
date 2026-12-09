"""Deterministic 'what stands out' observation sentences for the Home
page. These are pure string templates over values the CALLER has already
fetched from service/queries.py -- this module computes no statistics,
thresholds, or rankings itself. It only turns an already-determined
leader/value into a readable sentence, so it can never drift from the
real query results.
"""

from typing import Optional

from .formatting import format_currency_compact, format_hhi, format_integer


def top_supplier_insight(supplier_name: str, obligated_value: float) -> str:
    return (
        f"**{supplier_name}** holds the largest obligated value in this "
        f"sample, at {format_currency_compact(obligated_value)}."
    )


def concentration_insight(naics_label: str, hhi_value: float, band_label: str) -> str:
    return (
        f"**{naics_label}** shows {band_label.lower()} "
        f"(HHI {format_hhi(hhi_value)}) within this bounded sample."
    )


def agency_leader_insight(agency_name: str, award_count: int) -> str:
    return (
        f"**{agency_name}** issued the most awards in this sample, "
        f"with {format_integer(award_count)} contracts."
    )


def document_coverage_insight(filing_count: int, supplier_count: int) -> str:
    return (
        f"{format_integer(filing_count)} SEC filings are indexed, covering "
        f"{format_integer(supplier_count)} suppliers with a mapped CIK."
    )


def generic_insight(text: str) -> str:
    """Escape hatch for a page-specific observation that doesn't fit the
    templates above -- caller still supplies the exact, already-verified
    wording and values; this just standardizes how it's passed through."""
    return text


def render_insight_list(insights: list, columns=None) -> None:
    """Renders a list of insight strings as markdown bullets. Import
    streamlit lazily to keep this module importable in pure unit tests
    that only exercise the string-building functions above."""
    import streamlit as st

    target = columns if columns is not None else st
    for insight in insights:
        target.markdown(f"- {insight}")
