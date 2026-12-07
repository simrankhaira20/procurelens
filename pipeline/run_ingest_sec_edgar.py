"""CLI entrypoint: python -m pipeline.run_ingest_sec_edgar [--links config/sec_links.yaml]

Requires transform.py and link_sec_suppliers.py to have already run -- this
reads CIKs from supplier_external_links, which only exist once suppliers do.

Document rows are keyed by `cik`, not `supplier_id` (which stays NULL for
every SEC-sourced document): a CIK can map to more than one supplier record
(e.g. General Dynamics Information Technology and Electric Boat Corporation
both file under CIK 40533), and arbitrarily picking one as "the" owner would
silently misrepresent the other. See pipeline/document_queries.py for how
Day 4+ resolves "documents for supplier X" correctly through this.
"""

import argparse
import hashlib
import logging

import psycopg
import yaml

from config.logging import configure_logging
from config.settings import settings
from connectors.sec_edgar import SECEdgarConnector
from pipeline.ingest_runner import run_ingestion

logger = logging.getLogger(__name__)


def load_ciks(path: str) -> list:
    with open(path) as f:
        links = yaml.safe_load(f)["links"]
    return sorted({entry["cik"] for entry in links})


def _has_linked_supplier(conn, cik: int) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM supplier_external_links WHERE cik = %s LIMIT 1", (str(cik),))
        return cur.fetchone() is not None


def _record_document(conn, cik: int, raw_record_id, payload: dict) -> None:
    """Idempotent via the real UNIQUE(sha256) constraint -- safe to rerun."""
    html = payload.get("html", "")
    sha256 = hashlib.sha256(html.encode("utf-8")).hexdigest()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO documents (cik, document_type, source_url, sha256, raw_record_id)
            VALUES (%s, '10-K', %s, %s, %s)
            ON CONFLICT (sha256) DO NOTHING
            """,
            (str(cik), payload.get("document_url"), sha256, raw_record_id),
        )


def run(links_path: str = "config/sec_links.yaml") -> dict:
    ciks = load_ciks(links_path)
    connector = SECEdgarConnector()
    conn = psycopg.connect(settings.database_url, autocommit=True)

    def on_record(record, raw_record_id):
        payload = record.payload
        if "accession_number" in payload and "html" in payload:  # a 10-K document, not the submissions list
            cik = payload["cik"]
            if not _has_linked_supplier(conn, cik):
                logger.warning("no supplier linked to CIK=%s -- run link_sec_suppliers first", cik)
            _record_document(conn, cik, raw_record_id, payload)

    try:
        return run_ingestion(conn, connector, {"ciks": ciks}, on_record=on_record)
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description="Ingest SEC EDGAR filings for linked suppliers")
    parser.add_argument("--links", default="config/sec_links.yaml")
    args = parser.parse_args()
    configure_logging()
    run(args.links)


if __name__ == "__main__":
    main()
