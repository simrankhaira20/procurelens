"""Document Intelligence -- semantic search over SEC 10-K filing text, and
inspection of the facts the fact-extraction pipeline pulled from each
document. Both paths reuse service/queries.py, the same functions the AI
assistant and the optional MCP server call -- no SQL is written here.
"""

import logging

import streamlit as st

from dashboard.db import get_connection
from service import queries

logger = logging.getLogger(__name__)

st.set_page_config(page_title="Document Intelligence — ProcureLens", page_icon="📄", layout="wide")
conn = get_connection()

st.title("Document Intelligence")
st.caption(
    "Semantic search over the real SEC 10-K filings ingested in this sample, plus the "
    "structured facts the fact-extraction pipeline pulled from them."
)

st.subheader("Search filing excerpts")
col1, col2 = st.columns([3, 1])
with col1:
    query_text = st.text_input(
        "Search query",
        placeholder="e.g. cybersecurity risk, supply chain dependency, government shutdown",
    )
with col2:
    top_k = st.slider("Results", min_value=1, max_value=20, value=5)

supplier_filter = st.text_input(
    "Optional: restrict to one supplier (partial name)",
    placeholder="e.g. Leidos",
)

if query_text:
    try:
        result = queries.search_supplier_documents(
            conn, query=query_text, supplier_name=supplier_filter or None, top_k=top_k
        )
    except Exception:
        logger.exception("search_supplier_documents failed for query=%r", query_text)
        st.error("Something went wrong searching filing excerpts. Please try again.")
        result = None

    if result is not None:
        if not result.get("found", True) and "message" in result:
            st.warning(result["message"])
        elif not result["results"]:
            st.info("No matching excerpts found.")
        else:
            for r in result["results"]:
                with st.container(border=True):
                    st.markdown(
                        f"**{r['section_label'] or '(no section label)'}** · "
                        f"similarity `{r['similarity']:.3f}` · CIK `{r['cik']}` · "
                        f"[source filing]({r['source_url']})"
                    )
                    st.write(r["chunk_text"])
else:
    st.info("Enter a search query above to find relevant filing excerpts.")

st.divider()

st.subheader("Inspect extracted facts")
try:
    docs = queries.list_documents(conn)
except Exception:
    logger.exception("list_documents failed")
    st.error("Something went wrong loading the document list. Please try again.")
    docs = None

if docs is not None:
    if not docs:
        st.info("No documents ingested yet.")
    else:
        doc_labels = {
            f"{d['supplier_names']} — CIK {d['cik']} — {d['document_type']} ({str(d['document_id'])[:8]})": d["document_id"]
            for d in docs
        }
        selected_label = st.selectbox("Document", list(doc_labels.keys()))
        selected_id = doc_labels[selected_label]

        try:
            facts = queries.get_extracted_facts_for_document(conn, selected_id)
        except Exception:
            logger.exception("get_extracted_facts_for_document failed for document_id=%s", selected_id)
            st.error("Something went wrong loading extracted facts for this document. Please try again.")
            facts = None

        if facts is not None:
            if not facts:
                st.info("No extracted facts for this document yet.")
            else:
                for f in facts:
                    badge = "🔍 extracted fact" if f["fact_class"] == "extracted_fact" else "🧠 model interpretation"
                    with st.container(border=True):
                        st.markdown(f"**{badge}** · `{f['fact_type']}` · validation: `{f['validation_status']}`")
                        st.write(f["fact_value"])
                        with st.expander(f"Source excerpt ({f['section_label'] or 'no section label'})"):
                            st.write(f["chunk_text"])
                st.caption(
                    "Each fact is grounded in ONE selected excerpt per document, not a full-document "
                    "analysis. 'extracted_fact' means the model found that item explicitly stated in the "
                    "excerpt; 'model_interpretation' is the model's own summary of it — neither is "
                    "independently verified beyond the model having read that one excerpt."
                )
