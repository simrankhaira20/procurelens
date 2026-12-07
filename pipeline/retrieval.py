"""Semantic retrieval over document_chunks via pgvector cosine distance.
Query embedding happens locally (no paid API) through pipeline/embeddings.py.

Optional supplier_id filtering resolves relevant documents through
supplier_external_links.cik -- the same join as pipeline/document_queries.py
-- and never assumes documents.supplier_id is populated (it's NULL for
every SEC-sourced document; see db/schema.sql).
"""

from typing import List, Optional

from pipeline.embeddings import embed_query, to_pgvector_literal


def search_chunks(conn, query: str, supplier_id: Optional[str] = None, top_k: int = 5) -> List[dict]:
    """Returns up to top_k chunks ordered by similarity (descending), each
    with chunk_id, document_id, cik, source_url, section_label, chunk_text,
    and similarity. Empty query or no matching chunks returns []."""
    if not query or not query.strip():
        return []

    query_vector = to_pgvector_literal(embed_query(query))

    supplier_filter = ""
    params = {"query_vector": query_vector, "top_k": top_k}
    if supplier_id is not None:
        supplier_filter = """
            AND d.cik IN (
                SELECT sel.cik FROM supplier_external_links sel WHERE sel.supplier_id = %(supplier_id)s
            )
        """
        params["supplier_id"] = supplier_id

    sql = f"""
        SELECT
            dc.chunk_id, dc.document_id, d.cik, d.source_url, dc.section_label, dc.chunk_text,
            1 - (dc.embedding <=> %(query_vector)s::vector) AS similarity
        FROM document_chunks dc
        JOIN documents d ON d.document_id = dc.document_id
        WHERE dc.embedding IS NOT NULL
        {supplier_filter}
        ORDER BY dc.embedding <=> %(query_vector)s::vector
        LIMIT %(top_k)s
    """
    with conn.cursor() as cur:
        cur.execute(sql, params)
        columns = [desc[0] for desc in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]
