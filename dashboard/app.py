"""ProcureLens -- entry point. Streamlit's multipage convention: this
file's own content is the landing page; dashboard/pages/*.py appear in
the sidebar automatically, ordered by their numeric filename prefix.
"""

import logging

import streamlit as st

from dashboard.components.cards import error_state, methodology_disclosure
from dashboard.components.formatting import format_integer
from dashboard.components.insights import (
    concentration_insight,
    render_insight_list,
    top_supplier_insight,
)
from dashboard.components.layout import page_shell
from dashboard.components.metrics import kpi_row
from dashboard.components.theme import get_tokens
from dashboard.db import get_connection
from service.queries import DATASET_SCOPE_NOTE, get_dataset_summary, get_supplier_concentration, get_top_suppliers

logger = logging.getLogger(__name__)

st.set_page_config(page_title="ProcureLens", page_icon="📊", layout="wide")
page_shell(
    title="ProcureLens",
    subtitle="AI-powered supplier & procurement intelligence over real federal "
    "contract and SEC filing data.",
    active_nav="app.py",
)

try:
    conn = get_connection()
    summary = get_dataset_summary(conn)
except Exception:
    logger.exception("Failed to load the dataset summary")
    error_state("Something went wrong loading the dataset summary. Please try again.")
    st.stop()
tokens = get_tokens()

kpi_row(
    [
        {"label": "Contracts (sample)", "value": format_integer(summary["contract_count"])},
        {"label": "Suppliers", "value": format_integer(summary["supplier_count"])},
        {"label": "Agencies", "value": format_integer(summary["agency_count"])},
        {"label": "SEC Filings", "value": format_integer(summary["document_count"])},
    ]
)

st.markdown("<div style='margin-top:1.6rem;'></div>", unsafe_allow_html=True)

discover_col, insight_col = st.columns([3, 2], gap="large")

with discover_col:
    st.markdown(
        f"<h3 style='color:{tokens['text_primary']}; font-weight:600;'>Explore the platform</h3>",
        unsafe_allow_html=True,
    )
    nav_items = [
        ("Market overview", "Spend totals, top suppliers, concentration, and award-date trends.", "pages/1_executive_overview.py"),
        ("Supplier intelligence", "Profile a supplier: contracts, agency mix, SEC filings, risk signals.", "pages/2_supplier_intelligence.py"),
        ("Document intelligence", "Search SEC filings and inspect the facts extracted from them.", "pages/3_document_intelligence.py"),
        ("AI assistant", "Ask a question in plain language and get a cited, tool-grounded answer.", "pages/4_ai_assistant.py"),
    ]
    for label, description, path in nav_items:
        with st.container(border=True):
            st.markdown(
                f"<div style='font-weight:600; color:{tokens['text_primary']};'>{label}</div>"
                f"<div class='pl-caption' style='margin-bottom:0.4rem;'>{description}</div>",
                unsafe_allow_html=True,
            )
            st.page_link(path, label="Open", icon=":material/arrow_forward:")

with insight_col:
    st.markdown(
        f"<h3 style='color:{tokens['text_primary']}; font-weight:600;'>What stands out</h3>",
        unsafe_allow_html=True,
    )
    insights = []
    try:
        top = get_top_suppliers(conn, top_n=1)
        if top["suppliers"]:
            leader = top["suppliers"][0]
            insights.append(top_supplier_insight(leader["canonical_name"], leader["total_obligated_value"]))

        naics_labels = {
            "541512": "Computer Systems Design (541512)",
            "541330": "Engineering Services (541330)",
            "541611": "Admin/Mgmt Consulting (541611)",
        }
        most_concentrated = None
        for code, label in naics_labels.items():
            conc = get_supplier_concentration(conn, code)
            if conc.get("found") and (most_concentrated is None or conc["hhi"] > most_concentrated["hhi"]):
                most_concentrated = {**conc, "label": label}
        if most_concentrated:
            band_label = most_concentrated["concentration_band"].capitalize()
            insights.append(
                concentration_insight(most_concentrated["label"], most_concentrated["hhi"], band_label)
            )
    except Exception:
        logger.exception("Failed to compute Home page insights")
        insights = []

    if insights:
        render_insight_list(insights)
    else:
        st.info("Not enough data to surface insights yet.", icon=":material/info:")

st.markdown("<div style='margin-top:1.2rem;'></div>", unsafe_allow_html=True)
methodology_disclosure([DATASET_SCOPE_NOTE])
