"""Supplier Intelligence -- profile, contract history, agency
distribution, and linked SEC filings for one supplier. Resolves documents
through pipeline/document_queries.py's shared-CIK join (correct even for
a CIK shared by two suppliers, e.g. General Dynamics Information
Technology and Electric Boat Corporation), not documents.supplier_id.
"""

import pandas as pd
import streamlit as st

from dashboard.db import get_connection
from pipeline.document_queries import documents_for_supplier
from service import queries

st.set_page_config(page_title="Supplier Intelligence — ProcureLens", page_icon="🏢", layout="wide")
conn = get_connection()

st.title("Supplier Intelligence")

supplier_name = st.text_input(
    "Search supplier by name",
    placeholder="e.g. Leidos, Accenture Federal, CACI, Lockheed Martin",
)

if not supplier_name:
    st.info("Enter a supplier name above to see their profile.")
    st.stop()

profile = queries.get_supplier_profile(conn, supplier_name)

if not profile["found"]:
    st.warning(profile["message"])
    if profile.get("candidates"):
        st.write("Did you mean one of these? (This dataset resolves supplier identity by "
                 "exact UEI, not name — more than one legal entity can share a name.)")
        for c in profile["candidates"]:
            st.write(f"- {c['canonical_name']} (UEI: `{c['uei']}`)")
    st.stop()

st.caption(profile["dataset_scope"])

col1, col2, col3 = st.columns(3)
col1.metric("Awards (sample)", f"{profile['award_count']:,}")
col2.metric("Total Obligated", f"${profile['total_obligated_value']:,.0f}")
col3.metric("Total Potential (ceiling)", f"${profile['total_potential_value']:,.0f}")

st.write(f"**Canonical name**: {profile['canonical_name']}")
st.write(f"**UEI**: `{profile['uei']}`")
if profile["cik_links"]:
    cik_list = ", ".join(f"`{c}`" for c in profile["cik_links"])
    st.write(f"**Linked SEC CIK(s)**: {cik_list}")
else:
    st.write("**Linked SEC CIK(s)**: none — this supplier isn't one of the hand-curated SEC links.")

st.divider()
st.subheader("Contract History")
contracts = queries.get_supplier_contracts(conn, profile["supplier_id"])
if contracts:
    df = pd.DataFrame(contracts)
    display_df = df.copy()
    display_df["potential_value"] = display_df["potential_value"].map(lambda v: f"${v:,.0f}" if v is not None else "—")
    display_df["obligated_value"] = display_df["obligated_value"].map(lambda v: f"${v:,.0f}" if v is not None else "—")
    display_df = display_df[["source_award_id", "agency_name", "naics_code", "potential_value", "obligated_value", "award_date"]]
    display_df.columns = ["Award ID", "Agency", "NAICS", "Potential Value", "Obligated Value", "Award Date"]
    st.dataframe(display_df, use_container_width=True, hide_index=True)

    st.subheader("Agency Distribution")
    agency_totals = df.groupby("agency_name")["obligated_value"].sum().sort_values(ascending=False)
    st.bar_chart(agency_totals)
else:
    st.info("No contracts found for this supplier in the ingested sample.")

st.divider()
st.subheader("Related SEC Filings")
docs = documents_for_supplier(conn, profile["supplier_id"])
if docs:
    for d in docs:
        st.markdown(f"- **{d['document_type']}** · CIK `{d['cik']}` · [source filing]({d['source_url']})")
    st.caption(
        "A 10-K shown here may also be linked to other suppliers sharing the same CIK "
        "(e.g. a parent company's filing covering multiple subsidiaries) — it's the real "
        "filing, not a duplicate copy made for this supplier specifically."
    )
else:
    st.info("No linked SEC filings for this supplier (not one of the hand-curated SEC links).")
