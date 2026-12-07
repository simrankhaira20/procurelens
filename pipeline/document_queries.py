"""Read-side helper for resolving which documents are relevant to a supplier.

documents.supplier_id is NULL for every SEC-sourced document (see
run_ingest_sec_edgar.py) because a CIK can map to more than one supplier --
the document is stored once per CIK, not once per supplier. This is the one
place that join lives, so Day 4+ retrieval doesn't have to re-derive it.
"""

from typing import List


def documents_for_supplier(conn, supplier_id) -> List[dict]:
    """Every document belonging to any CIK linked to this supplier -- correct
    even when that CIK is shared with other suppliers (e.g. General Dynamics
    Information Technology and Electric Boat Corporation both resolve to the
    same 10-K via their shared CIK)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT d.document_id, d.document_type, d.source_url, d.cik, d.raw_record_id, d.retrieved_at
            FROM documents d
            JOIN supplier_external_links sel ON sel.cik = d.cik
            WHERE sel.supplier_id = %s
            ORDER BY d.retrieved_at DESC
            """,
            (supplier_id,),
        )
        columns = [desc[0] for desc in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]
