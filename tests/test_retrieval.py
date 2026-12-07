"""Integration tests against the live Postgres container for
pipeline/retrieval.py. Uses real embeddings (the local model) on genuinely
distinct topic text so ranking assertions are meaningful, not coincidental."""

import pytest

from pipeline.embeddings import embed_passages
from pipeline.retrieval import search_chunks

CIK_CYBER = "900801"
CIK_CAFETERIA = "900802"

CYBER_TEXT = (
    "Our cybersecurity program addresses risks from data breaches, ransomware "
    "attacks, and unauthorized access to sensitive government contract information."
)
CAFETERIA_TEXT = (
    "The employee cafeteria menu was updated this quarter to include more "
    "vegetarian and vegan lunch options for staff."
)


@pytest.fixture
def two_documents_different_topics(db_conn):
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO documents (cik, document_type, source_url, sha256) VALUES "
            "(%s, '10-K', 'https://example.test/cyber.htm', 'RETRIEVALTEST-SHA-CYBER') RETURNING document_id",
            (CIK_CYBER,),
        )
        doc_cyber = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO documents (cik, document_type, source_url, sha256) VALUES "
            "(%s, '10-K', 'https://example.test/cafeteria.htm', 'RETRIEVALTEST-SHA-CAFETERIA') RETURNING document_id",
            (CIK_CAFETERIA,),
        )
        doc_cafeteria = cur.fetchone()[0]

        cyber_vec = embed_passages([CYBER_TEXT])[0]
        cafeteria_vec = embed_passages([CAFETERIA_TEXT])[0]
        from pipeline.embeddings import to_pgvector_literal

        cur.execute(
            "INSERT INTO document_chunks (document_id, section_label, chunk_index, chunk_text, embedding) "
            "VALUES (%s, 'Item 1C. Cybersecurity', 0, %s, %s::vector)",
            (doc_cyber, CYBER_TEXT, to_pgvector_literal(cyber_vec)),
        )
        cur.execute(
            "INSERT INTO document_chunks (document_id, section_label, chunk_index, chunk_text, embedding) "
            "VALUES (%s, 'Item 5. Other', 0, %s, %s::vector)",
            (doc_cafeteria, CAFETERIA_TEXT, to_pgvector_literal(cafeteria_vec)),
        )

        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('Retrieval Test Supplier A', 'RETRIEVALUEI_A') "
            "RETURNING supplier_id"
        )
        supplier_a = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('Retrieval Test Supplier B (shares CIK)', 'RETRIEVALUEI_B') "
            "RETURNING supplier_id"
        )
        supplier_b = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('Retrieval Test Supplier Unlinked', 'RETRIEVALUEI_C') "
            "RETURNING supplier_id"
        )
        supplier_unlinked = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('Retrieval Test Supplier Both Topics', 'RETRIEVALUEI_D') "
            "RETURNING supplier_id"
        )
        supplier_both = cur.fetchone()[0]

        # Both A and B link to the SAME cyber-document CIK -- shared-CIK case.
        # "both" links to BOTH test CIKs, used only to scope ranking
        # comparisons to this test's own two documents (the live DB also
        # holds the real demo corpus, which would otherwise dominate an
        # unfiltered top-k search).
        cur.execute(
            "INSERT INTO supplier_external_links (supplier_id, cik, match_method, confidence) VALUES "
            "(%s, %s, 'manual', 1.0), (%s, %s, 'manual', 1.0), (%s, %s, 'manual', 1.0), (%s, %s, 'manual', 1.0)",
            (supplier_a, CIK_CYBER, supplier_b, CIK_CYBER, supplier_both, CIK_CYBER, supplier_both, CIK_CAFETERIA),
        )

    yield {
        "doc_cyber": doc_cyber,
        "doc_cafeteria": doc_cafeteria,
        "supplier_a": supplier_a,
        "supplier_b": supplier_b,
        "supplier_unlinked": supplier_unlinked,
        "supplier_both": supplier_both,
    }

    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM document_chunks WHERE document_id IN (%s, %s)", (doc_cyber, doc_cafeteria))
        cur.execute("DELETE FROM documents WHERE document_id IN (%s, %s)", (doc_cyber, doc_cafeteria))
        cur.execute("DELETE FROM supplier_external_links WHERE cik IN (%s, %s)", (CIK_CYBER, CIK_CAFETERIA))
        cur.execute(
            "DELETE FROM suppliers WHERE uei IN "
            "('RETRIEVALUEI_A', 'RETRIEVALUEI_B', 'RETRIEVALUEI_C', 'RETRIEVALUEI_D')"
        )


def test_semantic_search_ranks_relevant_chunk_first(db_conn, two_documents_different_topics):
    # Scoped to this test's own two documents via supplier_both -- the live
    # DB also holds the real demo corpus (hundreds of chunks from actual
    # 10-Ks), which would otherwise compete for top-k and make this
    # comparison meaningless.
    supplier_both = two_documents_different_topics["supplier_both"]
    results = search_chunks(
        db_conn, "What are the company's data breach and ransomware risks?",
        supplier_id=supplier_both, top_k=5,
    )
    matching_ids = [r["document_id"] for r in results]
    assert two_documents_different_topics["doc_cyber"] in matching_ids
    assert two_documents_different_topics["doc_cafeteria"] in matching_ids
    cyber_rank = matching_ids.index(two_documents_different_topics["doc_cyber"])
    cafeteria_rank = matching_ids.index(two_documents_different_topics["doc_cafeteria"])
    assert cyber_rank < cafeteria_rank


def test_result_contains_all_required_fields(db_conn, two_documents_different_topics):
    supplier_a = two_documents_different_topics["supplier_a"]
    results = search_chunks(db_conn, "cybersecurity data breach risk", supplier_id=supplier_a, top_k=1)
    assert len(results) == 1
    r = results[0]
    for field in ["chunk_id", "document_id", "cik", "source_url", "section_label", "chunk_text", "similarity"]:
        assert field in r
    assert r["cik"] == CIK_CYBER
    assert r["section_label"] == "Item 1C. Cybersecurity"


def test_supplier_filter_restricts_to_linked_documents_only(db_conn, two_documents_different_topics):
    supplier_a = two_documents_different_topics["supplier_a"]
    # A broad query that could match either document, but supplier_a is only
    # linked to the cyber document's CIK.
    results = search_chunks(db_conn, "company business operations", supplier_id=supplier_a, top_k=5)
    assert all(r["document_id"] == two_documents_different_topics["doc_cyber"] for r in results)
    assert all(r["cik"] == CIK_CYBER for r in results)


def test_supplier_filter_works_through_a_shared_cik(db_conn, two_documents_different_topics):
    """Supplier B shares CIK_CYBER with supplier A -- retrieval must resolve
    the same document for B too, not assume documents.supplier_id."""
    supplier_b = two_documents_different_topics["supplier_b"]
    results = search_chunks(db_conn, "cybersecurity risk", supplier_id=supplier_b, top_k=5)
    assert len(results) >= 1
    assert all(r["document_id"] == two_documents_different_topics["doc_cyber"] for r in results)


def test_supplier_with_no_linked_documents_returns_empty(db_conn, two_documents_different_topics):
    supplier_unlinked = two_documents_different_topics["supplier_unlinked"]
    results = search_chunks(db_conn, "cybersecurity risk", supplier_id=supplier_unlinked, top_k=5)
    assert results == []


def test_empty_query_returns_empty_list(db_conn):
    assert search_chunks(db_conn, "") == []
    assert search_chunks(db_conn, "   ") == []
