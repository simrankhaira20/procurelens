"""Executive Overview -- top-line spend, top suppliers, concentration,
and award-date trend. Every number comes through service/queries.py, the
same functions the AI assistant and the optional MCP server use -- a
metric is defined once, never recomputed differently here.
"""

import logging

import pandas as pd
import streamlit as st

from dashboard.components.badges import concentration_badge
from dashboard.components.cards import card_header, error_state, methodology_disclosure
from dashboard.components.charts import horizontal_bar_chart
from dashboard.components.formatting import format_currency_compact, format_currency_exact, format_hhi, format_integer
from dashboard.components.layout import page_shell
from dashboard.components.metrics import kpi_row
from dashboard.components.tables import styled_dataframe
from dashboard.components.theme import get_tokens
from dashboard.db import get_connection
from service import queries

logger = logging.getLogger(__name__)

st.set_page_config(page_title="Executive Overview — ProcureLens", page_icon="📊", layout="wide")
page_shell(
    title="Market Overview",
    subtitle="Spend totals, top suppliers, concentration, and award-date trends within the sample.",
    active_nav="pages/1_executive_overview.py",
)

try:
    conn = get_connection()
except Exception:
    logger.exception("Failed to connect to the database")
    error_state("Something went wrong connecting to the database. Please try again.")
    st.stop()
tokens = get_tokens()

NAICS_CHOICES = {
    "All (3 NAICS codes)": None,
    "541512 — Computer Systems Design": "541512",
    "541330 — Engineering Services": "541330",
    "541611 — Admin/Mgmt Consulting": "541611",
}
naics_label = st.selectbox("NAICS code", list(NAICS_CHOICES.keys()))
naics_filter = NAICS_CHOICES[naics_label]


def _render_page(conn, naics_filter) -> None:
    """All DB-dependent rendering for this page, wrapped once at the call
    site below -- any unexpected failure shows a sanitized message instead
    of a raw traceback (which could surface local file paths or, for a
    connection-level failure, DB host/user details)."""
    overall = queries.get_contract_spend(conn, naics_code=naics_filter)

    kpi_row(
        [
            {"label": "Contracts (sample)", "value": format_integer(overall["award_count"])},
            {
                "label": "Total Obligated",
                "value": format_currency_compact(overall["total_obligated_value"]),
                "help_text": format_currency_exact(overall["total_obligated_value"]),
            },
            {
                "label": "Total Potential (ceiling)",
                "value": format_currency_compact(overall["total_potential_value"]),
                "help_text": format_currency_exact(overall["total_potential_value"]),
            },
        ]
    )
    st.caption(
        "**Potential value** is the contract ceiling including unexercised options — "
        "not revenue, not cash received. **Obligated value** is what's actually been "
        "committed to date — also not revenue. Never the same number; treat them separately."
    )

    st.divider()

    left, right = st.columns([3, 2], gap="large")

    with left:
        card_header("Top Suppliers by Obligated Value")
        top = queries.get_top_suppliers(conn, naics_code=naics_filter, top_n=10)
        st.caption(top["ranking_caveat"])
        if top["suppliers"]:
            df = pd.DataFrame(top["suppliers"])
            horizontal_bar_chart(
                df,
                category_field="canonical_name",
                value_field="total_obligated_value",
                category_title="Supplier",
                value_title="Obligated Value ($)",
                hover_fields=["award_count"],
            )
            display_df = df.copy()
            display_df["total_obligated_value"] = display_df["total_obligated_value"].map(format_currency_exact)
            display_df.columns = ["Supplier", "UEI", "Obligated Value", "Awards"]
            with st.expander("Show supplier table"):
                styled_dataframe(display_df)
        else:
            st.info("No suppliers match this filter.", icon=":material/search_off:")

    with right:
        card_header("Supplier Concentration (HHI)")
        naics_codes_to_show = [naics_filter] if naics_filter else ["541512", "541330", "541611"]
        concentration_caveat = None
        for code in naics_codes_to_show:
            conc = queries.get_supplier_concentration(conn, code)
            with st.container(border=True):
                if conc["found"]:
                    row_label, row_value = st.columns([2, 1])
                    with row_label:
                        st.markdown(f"**NAICS {code}**")
                        concentration_badge(
                            {
                                "unconcentrated": "low",
                                "moderately concentrated": "moderate",
                                "highly concentrated": "high",
                            }.get(conc["concentration_band"], "moderate")
                        )
                    with row_value:
                        st.markdown(
                            f"<div style='text-align:right;'>"
                            f"<div class='pl-caption'>HHI</div>"
                            f"<div style=\"font-family:'Fraunces', Georgia, serif; "
                            f"font-variant-numeric:tabular-nums; font-size:1.6rem; "
                            f"font-weight:600; color:{tokens['accent']};\">{format_hhi(conc['hhi'])}</div>"
                            f"</div>",
                            unsafe_allow_html=True,
                        )
                    st.caption(
                        f"{conc['supplier_count']} suppliers · "
                        f"{format_currency_exact(conc['total_obligated_value'])} obligated"
                    )
                    concentration_caveat = conc.get("concentration_caveat")
                else:
                    st.markdown(f"**NAICS {code}**")
                    st.caption(conc["message"])
        if concentration_caveat:
            st.caption(concentration_caveat)
        st.caption(
            "HHI scale: <1,500 unconcentrated · 1,500–2,500 moderately concentrated · "
            ">2,500 highly concentrated."
        )

    st.divider()

    trend = queries.get_fiscal_year_activity(conn, naics_code=naics_filter, min_fiscal_year=2023)
    # Title and caveat both come from the query function itself (chart_title /
    # date_semantics_caveat), not hardcoded here -- this chart groups by
    # original award_date, not actual procurement activity, and the title must
    # never drift from that fact. See service/queries.py's ORIGINAL_AWARD_DATE_CAVEAT.
    card_header(trend["chart_title"])
    st.caption(trend["date_semantics_caveat"])
    if trend["rows"]:
        trend_df = pd.DataFrame(trend["rows"])
        trend_df["fiscal_year"] = trend_df["fiscal_year"].astype(str)
        horizontal_bar_chart(
            trend_df,
            category_field="fiscal_year",
            value_field="total_obligated_value",
            category_title="Fiscal Year",
            value_title="Obligated Value ($)",
            hover_fields=["award_count"],
            height=200,
        )
    else:
        st.info("No awards signed in FY2023 or later for this filter.", icon=":material/info:")
    st.caption(
        "Bounded to FY2023+ deliberately: the full ingested sample includes contracts whose "
        "original award_date goes back to 1998 (USAspending's filter matched award activity, "
        "not signing date) — an unbounded chart would show decades of scatter, not this "
        "signing-date distribution."
    )

    st.markdown("<div style='margin-top:1.0rem;'></div>", unsafe_allow_html=True)
    methodology_disclosure(
        [overall["dataset_scope"], trend["date_semantics_caveat"]],
        title="Methodology & scope",
    )


try:
    _render_page(conn, naics_filter)
except Exception:
    logger.exception("Failed to render the Market Overview page")
    error_state("Something went wrong loading this page. Please try again.")
