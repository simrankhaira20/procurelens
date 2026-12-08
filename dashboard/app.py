"""ProcureLens -- entry point. Streamlit's multipage convention: this
file's own content is the landing page; dashboard/pages/*.py appear in
the sidebar automatically, ordered by their numeric filename prefix.
"""

import streamlit as st

from dashboard.db import get_connection
from service.queries import get_dataset_summary

st.set_page_config(page_title="ProcureLens", page_icon="📊", layout="wide")

st.title("ProcureLens")
st.caption(
    "AI-powered supplier & procurement intelligence over real federal contract and "
    "SEC filing data."
)

summary = get_dataset_summary(get_connection())

col1, col2, col3, col4 = st.columns(4)
col1.metric("Contracts", f"{summary['contract_count']:,}")
col2.metric("Suppliers", f"{summary['supplier_count']:,}")
col3.metric("Agencies", f"{summary['agency_count']:,}")
col4.metric("SEC Filings", f"{summary['document_count']:,}")

st.divider()

st.markdown(
    """
Use the sidebar to navigate:
- **Executive Overview** — spend totals, top suppliers, concentration, activity trends
- **Supplier Intelligence** — profile, contract history, agency distribution, SEC filings
- **Document Intelligence** — search SEC filings, inspect extracted facts *(Day 7)*
- **AI Business Assistant** — ask a question in natural language, cited answers *(Day 7)*
"""
)

st.info(summary["dataset_scope"])
