"""CLI entrypoint: python -m pipeline.run_fact_extraction

Extracts structured facts for every document that has chunks but no facts
yet, via the configured MODEL_PROVIDER (Ollama by default -- no API key,
no spend). Safe to rerun: already-processed documents are skipped.
"""

import logging

from config.logging import configure_logging
from pipeline.fact_extraction import run

logger = logging.getLogger(__name__)


def main():
    configure_logging()
    result = run()
    logger.info(
        "documents processed=%d, facts created=%d, skipped (empty)=%d, failed=%d",
        result["documents_processed"],
        result["facts_created"],
        result["documents_skipped_empty"],
        result["documents_failed"],
    )
    if result["failures"]:
        for f in result["failures"]:
            logger.error("failure: document_id=%s error=%s", f["document_id"], f["error"])


if __name__ == "__main__":
    main()
