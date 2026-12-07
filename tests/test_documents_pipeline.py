"""Integration tests against the live Postgres container for
pipeline/documents.py: chunk persistence, idempotent reruns, and
changed-document (new sha256 -> new document_id) handling."""

import hashlib

import pytest
from psycopg.types.json import Json

from pipeline import documents as documents_module

SOURCE = "test_doc_pipeline_source"
TEST_CIK = "900777"

SAMPLE_HTML = """
<html><body>
<div style="display:none"><ix:hidden>hidden xbrl metadata that must not leak</ix:hidden></div>
<p>Item 1. Business</p>
<p>""" + ("This company designs and manufactures widgets for the federal government. " * 40) + """</p>
<p>Item 1A. Risk Factors</p>
<p>""" + ("Our business is subject to significant risks from government contracting cycles. " * 40) + """</p>
</body></html>
"""

EMPTY_HTML = "<html><body><script>var x = 1;</script></body></html>"


def _insert_raw_record(conn, source_record_id: str, html: str) -> int:
    payload = {"cik": TEST_CIK, "accession_number": source_record_id, "html": html}
    content_hash = hashlib.sha256(str(payload).encode()).hexdigest()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO raw_records (source_name, source_record_id, payload, content_hash)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (SOURCE, source_record_id, Json(payload), content_hash),
        )
        return cur.fetchone()[0]


def _insert_document(conn, raw_record_id: int, html: str) -> str:
    sha256 = hashlib.sha256(html.encode("utf-8")).hexdigest()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO documents (cik, document_type, source_url, sha256, raw_record_id)
            VALUES (%s, '10-K', %s, %s, %s)
            RETURNING document_id
            """,
            (TEST_CIK, "https://example.test/fake-10k.htm", sha256, raw_record_id),
        )
        return cur.fetchone()[0]


@pytest.fixture
def cleanup(db_conn):
    yield
    with db_conn.cursor() as cur:
        cur.execute(
            "DELETE FROM document_chunks WHERE document_id IN "
            "(SELECT document_id FROM documents WHERE cik = %s)",
            (TEST_CIK,),
        )
        cur.execute("DELETE FROM documents WHERE cik = %s", (TEST_CIK,))
        cur.execute("DELETE FROM raw_records WHERE source_name = %s", (SOURCE,))


def test_process_document_creates_chunks_with_embeddings(db_conn, cleanup):
    raw_id = _insert_raw_record(db_conn, "ACC-DOC-1", SAMPLE_HTML)
    document_id = _insert_document(db_conn, raw_id, SAMPLE_HTML)

    result = documents_module.process_document(
        db_conn, {"document_id": document_id, "raw_record_id": raw_id, "cik": TEST_CIK}
    )

    assert result["status"] == "processed"
    assert result["chunks"] > 0

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT section_label, chunk_index, embedding IS NOT NULL FROM document_chunks "
            "WHERE document_id = %s ORDER BY chunk_index",
            (document_id,),
        )
        rows = cur.fetchall()
    assert len(rows) == result["chunks"]
    assert all(has_embedding for _, _, has_embedding in rows)
    labels = {label for label, _, _ in rows}
    assert "Item 1. Business" in labels
    assert "Item 1A. Risk Factors" in labels
    # hidden XBRL metadata must not have leaked into any chunk
    with db_conn.cursor() as cur:
        cur.execute("SELECT chunk_text FROM document_chunks WHERE document_id = %s", (document_id,))
        all_text = " ".join(r[0] for r in cur.fetchall())
    assert "hidden xbrl metadata" not in all_text


def test_rerunning_the_full_pipeline_does_not_duplicate_chunks(db_conn, cleanup):
    raw_id = _insert_raw_record(db_conn, "ACC-DOC-2", SAMPLE_HTML)
    _insert_document(db_conn, raw_id, SAMPLE_HTML)

    result1 = documents_module.run()
    count_after_first = _chunk_count_for_cik(db_conn)
    result2 = documents_module.run()  # fetch_pending_documents should find nothing left to do
    count_after_second = _chunk_count_for_cik(db_conn)

    assert count_after_first > 0
    assert count_after_second == count_after_first  # no duplicates


def test_empty_document_is_skipped_not_failed(db_conn, cleanup):
    raw_id = _insert_raw_record(db_conn, "ACC-DOC-3", EMPTY_HTML)
    document_id = _insert_document(db_conn, raw_id, EMPTY_HTML)

    result = documents_module.process_document(
        db_conn, {"document_id": document_id, "raw_record_id": raw_id, "cik": TEST_CIK}
    )

    assert result["status"] == "empty"
    assert result["error"] is None
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM document_chunks WHERE document_id = %s", (document_id,))
        (count,) = cur.fetchone()
    assert count == 0


def test_changed_document_content_gets_its_own_document_id_and_chunks(db_conn, cleanup):
    """A changed filing produces a new sha256 -> new document_id (Day 3's
    existing versioning design) -- the old document's chunks must stay
    exactly as they were, untouched by the new version's processing."""
    raw_id_1 = _insert_raw_record(db_conn, "ACC-DOC-4", SAMPLE_HTML)
    doc_id_1 = _insert_document(db_conn, raw_id_1, SAMPLE_HTML)
    documents_module.process_document(db_conn, {"document_id": doc_id_1, "raw_record_id": raw_id_1, "cik": TEST_CIK})

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM document_chunks WHERE document_id = %s", (doc_id_1,))
        (original_chunk_count,) = cur.fetchone()
    assert original_chunk_count > 0

    changed_html = SAMPLE_HTML.replace("widgets", "gadgets")
    raw_id_2 = _insert_raw_record(db_conn, "ACC-DOC-5", changed_html)
    doc_id_2 = _insert_document(db_conn, raw_id_2, changed_html)
    assert doc_id_2 != doc_id_1

    documents_module.process_document(db_conn, {"document_id": doc_id_2, "raw_record_id": raw_id_2, "cik": TEST_CIK})

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM document_chunks WHERE document_id = %s", (doc_id_1,))
        (count_after,) = cur.fetchone()
    assert count_after == original_chunk_count  # untouched by the new version


def test_fetch_pending_documents_excludes_already_processed(db_conn, cleanup):
    raw_id = _insert_raw_record(db_conn, "ACC-DOC-6", SAMPLE_HTML)
    document_id = _insert_document(db_conn, raw_id, SAMPLE_HTML)

    pending_before = [d for d in documents_module.fetch_pending_documents(db_conn) if d["document_id"] == document_id]
    assert len(pending_before) == 1

    documents_module.process_document(db_conn, {"document_id": document_id, "raw_record_id": raw_id, "cik": TEST_CIK})

    pending_after = [d for d in documents_module.fetch_pending_documents(db_conn) if d["document_id"] == document_id]
    assert pending_after == []


def _chunk_count_for_cik(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM document_chunks WHERE document_id IN "
            "(SELECT document_id FROM documents WHERE cik = %s)",
            (TEST_CIK,),
        )
        return cur.fetchone()[0]


# --- PART (follow-up): final embedding-input guard, not just the fixed label reserve ---

class TestSafePassageInput:
    """_safe_passage_input validates build_passage_input's ACTUAL output
    against the model's real MAX_SEQ_TOKENS, rather than only trusting
    chunking.py's fixed LABEL_RESERVE_TOKENS margin. No DB needed -- pure
    function, just the real tokenizer."""

    def test_normal_label_and_body_pass_through_unmodified(self):
        from pipeline.chunking import count_tokens
        from pipeline.embeddings import build_passage_input

        label = "Item 1A. Risk Factors"
        body = "We face ordinary operational risks."
        result = documents_module._safe_passage_input(label, body)
        assert result == build_passage_input(label, body)
        assert count_tokens(result) <= 512

    def test_artificially_long_section_label_falls_back_to_body_only(self):
        """A section_label far longer than anything chunking.py's
        LABEL_RESERVE_TOKENS was sized for -- must not crash, must not
        silently truncate, must fall back to the body alone."""
        from pipeline.chunking import MAX_SEQ_TOKENS, count_tokens

        artificially_long_label = "Item 1A. " + ("Extremely Verbose Risk Factor Heading Text " * 200)
        body = "We face ordinary operational risks in our business."

        assert count_tokens(artificially_long_label + "\n" + body) > MAX_SEQ_TOKENS  # confirm it's a real overflow

        result = documents_module._safe_passage_input(artificially_long_label, body)

        assert count_tokens(result) <= MAX_SEQ_TOKENS
        assert result == body  # fell back to body-only, not a truncated hybrid

    def test_fallback_result_is_still_embeddable(self):
        """The fallback isn't just token-count-safe in theory -- it must
        actually embed without the model's own truncation warning firing."""
        from pipeline.embeddings import embed_passages

        artificially_long_label = "Item 1A. " + ("Extremely Verbose Risk Factor Heading Text " * 200)
        body = "We face ordinary operational risks in our business."
        result = documents_module._safe_passage_input(artificially_long_label, body)
        vectors = embed_passages([result])
        assert len(vectors) == 1
        assert len(vectors[0]) == 384

    def test_body_alone_exceeding_the_limit_raises_rather_than_truncating(self):
        """Simulates chunking.py's own guarantee being violated (a
        chunk_text body that is itself already oversized) -- must raise a
        clear error, never silently truncate it to fit."""
        huge_body = "word " * 5000  # far beyond MAX_SEQ_TOKENS on its own
        with pytest.raises(ValueError, match="exceeds MAX_SEQ_TOKENS"):
            documents_module._safe_passage_input("Item 1A. Risk Factors", huge_body)
