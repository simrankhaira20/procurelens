"""Centralized number/currency/date formatting for the dashboard -- the one
place display rules live, so every page presents the same value the same
way. Pure functions, no Streamlit or DB dependency: these only format
values a query function already returned, never compute a new one.

Design-brief rule (never violated here): compact display never changes,
rounds before, or otherwise alters the underlying numeric value passed
in -- callers that need the precise figure (a tooltip, a detailed table)
use format_currency_exact()/format_integer() on the SAME raw value.
"""

import math
from datetime import date, datetime
from decimal import Decimal
from typing import Optional, Union

Number = Union[int, float, Decimal]

PLACEHOLDER = "—"  # null/non-finite display -- never a blank string or "N/A" (inconsistent elsewhere)


def _is_finite_number(value) -> bool:
    # psycopg returns NUMERIC/DECIMAL columns as decimal.Decimal, not float --
    # query functions that don't explicitly cast with float() (e.g.
    # get_supplier_contracts) hand these straight through, so Decimal must be
    # accepted here or every such value would silently render as PLACEHOLDER.
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, Decimal):
        return value.is_finite()
    if not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def format_currency_compact(value: Optional[Number], decimals: int = 1) -> str:
    """$234,804,825,100 -> "$234.8B". Never truncates with an ellipsis --
    always resolves to a full, readable compact figure."""
    if not _is_finite_number(value):
        return PLACEHOLDER
    sign = "-" if value < 0 else ""
    magnitude = abs(value)
    if magnitude >= 1_000_000_000:
        return f"{sign}${magnitude / 1_000_000_000:.{decimals}f}B"
    if magnitude >= 1_000_000:
        return f"{sign}${magnitude / 1_000_000:.{decimals}f}M"
    if magnitude >= 1_000:
        return f"{sign}${magnitude / 1_000:.{decimals}f}K"
    return f"{sign}${magnitude:,.0f}"


def format_currency_exact(value: Optional[Number]) -> str:
    """Full, uncompacted dollar figure for tooltips and detailed tables."""
    if not _is_finite_number(value):
        return PLACEHOLDER
    if float(value).is_integer():
        return f"${value:,.0f}"
    return f"${value:,.2f}"


def format_number_compact(value: Optional[Number], decimals: int = 1) -> str:
    """Same compact rule as currency, no $ -- for counts/volumes, not money."""
    if not _is_finite_number(value):
        return PLACEHOLDER
    sign = "-" if value < 0 else ""
    magnitude = abs(value)
    if magnitude >= 1_000_000_000:
        return f"{sign}{magnitude / 1_000_000_000:.{decimals}f}B"
    if magnitude >= 1_000_000:
        return f"{sign}{magnitude / 1_000_000:.{decimals}f}M"
    if magnitude >= 1_000:
        return f"{sign}{magnitude / 1_000:.{decimals}f}K"
    return f"{sign}{magnitude:,.0f}"


def format_integer(value: Optional[Number]) -> str:
    if not _is_finite_number(value):
        return PLACEHOLDER
    return f"{round(value):,}"


def format_percentage(value: Optional[Number], decimals: int = 1) -> str:
    if not _is_finite_number(value):
        return PLACEHOLDER
    return f"{value:.{decimals}f}%"


def format_hhi(value: Optional[Number]) -> str:
    """HHI is a plain 0-10000 index score -- never a currency symbol, never
    a percentage sign, regardless of how it's classified elsewhere."""
    if not _is_finite_number(value):
        return PLACEHOLDER
    return f"{value:,.0f}"


def format_date(value) -> str:
    if value is None:
        return PLACEHOLDER
    if isinstance(value, (date, datetime)):
        return value.strftime("%b %d, %Y")
    text = str(value).strip()
    return text if text else PLACEHOLDER
