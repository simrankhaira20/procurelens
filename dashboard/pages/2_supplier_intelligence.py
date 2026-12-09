"""Supplier Intelligence -- profile, contract history, agency
distribution, and linked SEC filings for one supplier. Resolves documents
through pipeline/document_queries.py's shared-CIK join (correct even for
a CIK shared by two suppliers, e.g. General Dynamics Information
Technology and Electric Boat Corporation), not documents.supplier_id.
"""

import logging

import pandas as pd
import streamlit as st

from dashboard.components.badges import fact_class_badge
from dashboard.components.cards import (
    card_header,
    empty_state,
    error_state,
    escaped_identity_block,
    methodology_disclosure,
)
from dashboard.components.charts import horizontal_bar_chart
from dashboard.components.formatting import format_currency_compact, format_currency_exact, format_integer
from dashboard.components.layout import page_shell
from dashboard.components.metrics import kpi_row
from dashboard.components.tables import styled_dataframe
from dashboard.components.theme import get_tokens
from dashboard.db import get_connection
from pipeline.document_queries import documents_for_supplier
from service import queries

logger = logging.getLogger(__name__)

st.set_page_config(page_title="Supplier Intelligence — ProcureLens", page_icon="🏢", layout="wide")
page_shell(
    title="Supplier Intelligence",
    subtitle="Profile a supplier: contract history, agency mix, SEC filings, and extracted risk evidence.",
    active_nav="pages/2_supplier_intelligence.py",
)

try:
    conn = get_connection()
except Exception:
    logger.exception("Failed to connect to the database")
    error_state("Something went wrong connecting to the database. Please try again.")
    st.stop()
tokens = get_tokens()

SUGGESTIONS = ["Leidos", "Accenture Federal", "CACI", "Lockheed Martin"]

if "supplier_search_value" not in st.session_state:
    st.session_state["supplier_search_value"] = ""


def _select_supplier(name: str) -> None:
    # Runs before this script's next pass instantiates the text_input below,
    # so writing the bound key here is allowed (unlike doing it after the
    # widget has already been created in the current run).
    st.session_state["supplier_search_value"] = name


supplier_name = st.text_input(
    "Search supplier by name",
    placeholder="e.g. Leidos, Accenture Federal, CACI, Lockheed Martin",
    key="supplier_search_value",
)

if not supplier_name:
    empty_state("Enter a supplier name above to see their profile.")
    st.markdown(
        "<p class='pl-caption' style='margin-top:0.8rem;'>Try one of these:</p>",
        unsafe_allow_html=True,
    )
    suggestion_cols = st.columns(len(SUGGESTIONS))
    for col, name in zip(suggestion_cols, SUGGESTIONS):
        col.button(name, use_container_width=True, on_click=_select_supplier, args=(name,))
    st.stop()

try:
    profile = queries.get_supplier_profile(conn, supplier_name)
except Exception:
    logger.exception("get_supplier_profile failed for supplier_name=%r", supplier_name)
    error_state("Something went wrong looking up this supplier. Please try again.")
    st.stop()

if not profile["found"]:
    st.warning(profile["message"])
    if profile.get("candidates"):
        st.markdown(
            "Did you mean one of these? (This dataset resolves supplier identity by "
            "exact UEI, not name — more than one legal entity can share a name.)"
        )
        for c in profile["candidates"]:
            st.markdown(f"- {c['canonical_name']} (UEI: `{c['uei']}`)")
    st.stop()

def _render_overview_tab() -> None:
    kpi_row(
        [
            {"label": "Awards (sample)", "value": format_integer(profile["award_count"])},
            {
                "label": "Total Obligated",
                "value": format_currency_compact(profile["total_obligated_value"]),
                "help_text": format_currency_exact(profile["total_obligated_value"]),
            },
            {
                "label": "Total Potential (ceiling)",
                "value": format_currency_compact(profile["total_potential_value"]),
                "help_text": format_currency_exact(profile["total_potential_value"]),
            },
        ]
    )
    st.markdown("<div style='margin-top:0.8rem;'></div>", unsafe_allow_html=True)
    with st.container(border=True):
        st.markdown(
            escaped_identity_block(tokens, profile["canonical_name"], profile["uei"]),
            unsafe_allow_html=True,
        )
        if profile["cik_links"]:
            cik_list = ", ".join(f"`{c}`" for c in profile["cik_links"])
            st.markdown(f"**Linked SEC CIK(s)**: {cik_list}")
        else:
            st.markdown("**Linked SEC CIK(s)**: none — this supplier isn't one of the hand-curated SEC links.")
    methodology_disclosure([profile["dataset_scope"]])


def _render_contracts_tab() -> None:
    card_header("Contract History")
    contracts = queries.get_supplier_contracts(conn, profile["supplier_id"])
    if contracts:
        df = pd.DataFrame(contracts)
        display_df = df.copy()
        display_df["potential_value"] = display_df["potential_value"].map(format_currency_exact)
        display_df["obligated_value"] = display_df["obligated_value"].map(format_currency_exact)
        display_df = display_df[
            ["source_award_id", "agency_name", "naics_code", "potential_value", "obligated_value", "award_date"]
        ]
        display_df.columns = ["Award ID", "Agency", "NAICS", "Potential Value", "Obligated Value", "Award Date"]
        styled_dataframe(display_df)

        st.markdown("<div style='margin-top:1.2rem;'></div>", unsafe_allow_html=True)
        card_header("Agency Distribution")
        agency_df = (
            df.groupby("agency_name", as_index=False)["obligated_value"]
            .sum()
            .sort_values("obligated_value", ascending=False)
        )
        horizontal_bar_chart(
            agency_df,
            category_field="agency_name",
            value_field="obligated_value",
            category_title="Agency",
            value_title="Obligated Value ($)",
        )
    else:
        empty_state("No contracts found for this supplier in the ingested sample.")


def _render_filings_tab() -> None:
    card_header("Related SEC Filings")
    docs = documents_for_supplier(conn, profile["supplier_id"])
    if docs:
        for d in docs:
            with st.container(border=True):
                st.markdown(
                    f"**{d['document_type']}** · CIK `{d['cik']}` · "
                    f"[source filing]({d['source_url']})"
                )
        st.caption(
            "A 10-K shown here may also be linked to other suppliers sharing the same CIK "
            "(e.g. a parent company's filing covering multiple subsidiaries) — it's the real "
            "filing, not a duplicate copy made for this supplier specifically."
        )
    else:
        empty_state("No linked SEC filings for this supplier (not one of the hand-curated SEC links).")


def _render_risk_tab() -> None:
    card_header("Risk & Evidence")
    docs = documents_for_supplier(conn, profile["supplier_id"])
    any_facts = False
    if docs:
        for d in docs:
            facts = queries.get_extracted_facts_for_document(conn, d["document_id"])
            if not facts:
                continue
            any_facts = True
            st.markdown(f"**{d['document_type']}** · CIK `{d['cik']}`")
            for fact in facts:
                with st.container(border=True):
                    col_a, col_b = st.columns([3, 1])
                    with col_a:
                        st.markdown(f"**{fact['fact_type']}**: {fact['fact_value']}")
                        section = fact["section_label"] or "Unlabeled section"
                        st.caption(f"“{fact['chunk_text'][:280]}…” — {section}")
                    with col_b:
                        fact_class_badge(fact["fact_class"])
                        st.caption(fact["validation_status"])
    if not any_facts:
        empty_state("No extracted facts available for this supplier's linked filings yet.")
    st.caption(
        "Each fact is grounded in one selected excerpt from the filing, not a full-document "
        "analysis — a fact being listed here means the model found that item named in that "
        "excerpt, not that it has been independently verified."
    )


def _render_tab_safely(render_fn, tab_label: str) -> None:
    try:
        render_fn()
    except Exception:
        logger.exception("Failed to render the %s tab for supplier_id=%s", tab_label, profile.get("supplier_id"))
        error_state(f"Something went wrong loading the {tab_label} tab. Please try again.")


tab_overview, tab_contracts, tab_filings, tab_risk = st.tabs(
    ["Overview", "Contracts", "Financial Filings", "Risk & Evidence"]
)

with tab_overview:
    _render_tab_safely(_render_overview_tab, "Overview")

with tab_contracts:
    _render_tab_safely(_render_contracts_tab, "Contracts")

with tab_filings:
    _render_tab_safely(_render_filings_tab, "Financial Filings")

with tab_risk:
    _render_tab_safely(_render_risk_tab, "Risk & Evidence")
