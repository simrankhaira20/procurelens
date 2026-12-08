"""Executive Overview -- top-line spend, top suppliers, concentration,
and activity trend. Every number comes through service/queries.py, the
same functions the AI assistant and the optional MCP server use -- a
metric is defined once, never recomputed differently here.
"""

import pandas as pd
import streamlit as st

from dashboard.db import get_connection
from service import queries

st.set_page_config(page_title="Executive Overview — ProcureLens", page_icon="📊", layout="wide")
conn = get_connection()

st.title("Executive Overview")

NAICS_CHOICES = {
    "All (3 NAICS codes)": None,
    "541512 — Computer Systems Design": "541512",
    "541330 — Engineering Services": "541330",
    "541611 — Admin/Mgmt Consulting": "541611",
}
naics_label = st.selectbox("NAICS code", list(NAICS_CHOICES.keys()))
naics_filter = NAICS_CHOICES[naics_label]

overall = queries.get_contract_spend(conn, naics_code=naics_filter)
st.caption(overall["dataset_scope"])

col1, col2, col3 = st.columns(3)
col1.metric("Contracts (sample)", f"{overall['award_count']:,}")
col2.metric("Total Obligated Value", f"${overall['total_obligated_value']:,.0f}")
col3.metric("Total Potential Value (ceiling)", f"${overall['total_potential_value']:,.0f}")
st.caption(
    "**Potential value** is the contract ceiling including unexercised options — "
    "not revenue, not cash received. **Obligated value** is what's actually been "
    "committed to date — also not revenue. Never the same number; treat them separately."
)

st.divider()

left, right = st.columns([3, 2])

with left:
    st.subheader("Top Suppliers by Obligated Value")
    top = queries.get_top_suppliers(conn, naics_code=naics_filter, top_n=10)
    st.caption(top["ranking_caveat"])
    if top["suppliers"]:
        df = pd.DataFrame(top["suppliers"])
        chart_df = df.set_index("canonical_name")[["total_obligated_value"]]
        st.bar_chart(chart_df)
        display_df = df.copy()
        display_df["total_obligated_value"] = display_df["total_obligated_value"].map(lambda v: f"${v:,.0f}")
        display_df.columns = ["Supplier", "UEI", "Obligated Value", "Awards"]
        st.dataframe(display_df, use_container_width=True, hide_index=True)
    else:
        st.info("No suppliers match this filter.")

with right:
    st.subheader("Supplier Concentration (HHI)")
    naics_codes_to_show = [naics_filter] if naics_filter else ["541512", "541330", "541611"]
    concentration_caveat = None
    for code in naics_codes_to_show:
        conc = queries.get_supplier_concentration(conn, code)
        if conc["found"]:
            st.metric(
                f"NAICS {code} — {conc['concentration_band']}",
                f"HHI {conc['hhi']:.0f}",
                help=f"{conc['supplier_count']} suppliers, ${conc['total_obligated_value']:,.0f} obligated",
            )
            concentration_caveat = conc.get("concentration_caveat")
        else:
            st.write(f"**NAICS {code}**: {conc['message']}")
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
st.subheader(trend["chart_title"])
st.caption(trend["date_semantics_caveat"])
if trend["rows"]:
    trend_df = pd.DataFrame(trend["rows"]).set_index("fiscal_year")[["total_obligated_value"]]
    st.bar_chart(trend_df)
else:
    st.info("No awards signed in FY2023 or later for this filter.")
st.caption(
    "Bounded to FY2023+ deliberately: the full ingested sample includes contracts whose "
    "original award_date goes back to 1998 (USAspending's filter matched award activity, "
    "not signing date) — an unbounded chart would show decades of scatter, not this "
    "signing-date distribution."
)
