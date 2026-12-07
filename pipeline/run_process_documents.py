"""CLI entrypoint: python -m pipeline.run_process_documents

Processes every `documents` row that doesn't have chunks yet: extract text,
chunk, embed locally, persist. Safe to rerun -- already-processed documents
are skipped (see pipeline/documents.py for the idempotency argument).
"""

import logging

from config.logging import configure_logging
from pipeline.documents import run

logger = logging.getLogger(__name__)


def main():
    configure_logging()
    result = run()
    logger.info(
        "documents processed=%d, chunks created=%d, skipped (empty)=%d, failed=%d",
        result["documents_processed"],
        result["chunks_created"],
        result["documents_skipped_empty"],
        result["documents_failed"],
    )
    if result["failures"]:
        for f in result["failures"]:
            logger.error("failure: document_id=%s cik=%s error=%s", f["document_id"], f["cik"], f["error"])


if __name__ == "__main__":
    main()
