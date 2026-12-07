"""Orchestrates document processing: extract -> chunk -> embed -> persist,
for every `documents` row that doesn't have chunks yet.

Idempotency relies on an existing invariant from Day 3's ingestion design,
not new logic: run_ingest_sec_edgar.py's documents table is keyed by
sha256(html), with ON CONFLICT (sha256) DO NOTHING -- an existing document
row's raw_record_id never changes after creation, and a genuinely changed
filing produces a brand-new document_id (new sha256) rather than mutating
the old row. So "does this document_id already have chunks" is a fully
reliable signal for "already processed", and an old document version's
chunks are naturally preserved as a distinct, correctly-versioned record
rather than silently overwritten.
"""

import logging

import psycopg

from config.logging import configure_logging
from config.settings import settings
from pipeline.chunking import chunk_text
from pipeline.embeddings import build_passage_input, embed_passages, to_pgvector_literal
from pipeline.text_extraction import extract_text

logger = logging.getLogger(__name__)

MIN_EXTRACTED_TEXT_CHARS = 200  # below this, treat as "nothing usable", not a failure


def fetch_pending_documents(conn) -> list:
    """Documents with no chunks yet -- the idempotency boundary."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT d.document_id, d.raw_record_id, d.cik, d.source_url
            FROM documents d
            WHERE d.raw_record_id IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM document_chunks dc WHERE dc.document_id = d.document_id)
            ORDER BY d.retrieved_at
            """
        )
        columns = [desc[0] for desc in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def get_html_for_document(conn, raw_record_id: int) -> str:
    with conn.cursor() as cur:
        cur.execute("SELECT payload->>'html' FROM raw_records WHERE id = %s", (raw_record_id,))
        row = cur.fetchone()
    return row[0] if row and row[0] else ""


def store_chunks(conn, document_id, chunks: list, embeddings: list) -> int:
    """Writes every chunk for one document atomically: either all of them
    land, or none do. ON DELETE first + fresh INSERT (rather than per-row
    upsert) is what "rerun never duplicates" and "replace, don't retain
    stale chunks" both reduce to here -- this only runs for documents that
    passed fetch_pending_documents's not-yet-processed check, but staying
    transactional protects against a failure partway through a large
    document's chunk batch leaving it half-written."""
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("DELETE FROM document_chunks WHERE document_id = %s", (document_id,))
            for chunk, vector in zip(chunks, embeddings):
                cur.execute(
                    """
                    INSERT INTO document_chunks (document_id, section_label, chunk_index, chunk_text, embedding)
                    VALUES (%s, %s, %s, %s, %s::vector)
                    """,
                    (
                        document_id,
                        chunk["section_label"],
                        chunk["chunk_index"],
                        chunk["chunk_text"],
                        to_pgvector_literal(vector),
                    ),
                )
    return len(chunks)


def process_document(conn, document: dict) -> dict:
    """Returns {"status": "processed" | "empty" | "failed", "chunks": int, "error": str | None}."""
    html = get_html_for_document(conn, document["raw_record_id"])
    text = extract_text(html)
    if len(text) < MIN_EXTRACTED_TEXT_CHARS:
        return {"status": "empty", "chunks": 0, "error": None}

    chunks = chunk_text(text)
    if not chunks:
        return {"status": "empty", "chunks": 0, "error": None}

    # Embedding input includes the section heading (see embeddings.build_passage_input);
    # chunk_text itself, stored below unchanged, stays body-only for display/evidence.
    passage_inputs = [build_passage_input(c["section_label"], c["chunk_text"]) for c in chunks]
    embeddings = embed_passages(passage_inputs)
    written = store_chunks(conn, document["document_id"], chunks, embeddings)
    return {"status": "processed", "chunks": written, "error": None}


def run() -> dict:
    conn = psycopg.connect(settings.database_url, autocommit=True)
    pending = fetch_pending_documents(conn)

    processed = 0
    skipped_empty = 0
    failed = 0
    chunks_created = 0
    failures = []

    try:
        for doc in pending:
            try:
                result = process_document(conn, doc)
            except Exception as exc:
                failed += 1
                logger.error(
                    "failed to process document_id=%s cik=%s: %s", doc["document_id"], doc["cik"], exc
                )
                failures.append({"document_id": str(doc["document_id"]), "cik": doc["cik"], "error": str(exc)})
                continue

            if result["status"] == "processed":
                processed += 1
                chunks_created += result["chunks"]
            elif result["status"] == "empty":
                skipped_empty += 1
                logger.warning("document_id=%s cik=%s produced no usable text/chunks", doc["document_id"], doc["cik"])
    finally:
        conn.close()

    logger.info(
        "document processing complete: processed=%d chunks_created=%d skipped_empty=%d failed=%d",
        processed, chunks_created, skipped_empty, failed,
    )
    return {
        "documents_processed": processed,
        "chunks_created": chunks_created,
        "documents_skipped_empty": skipped_empty,
        "documents_failed": failed,
        "failures": failures,
    }


def main():
    configure_logging()
    result = run()
    logger.info("result: %s", result)


if __name__ == "__main__":
    main()
