"""CLI entrypoint: python -m pipeline.run_ingest_sec_edgar [--links config/sec_links.yaml]

Requires transform.py and link_sec_suppliers.py to have already run -- this
reads CIKs from supplier_external_links, which only exist once suppliers do.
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


def _supplier_id_for_cik(conn, cik: int):
    """KNOWN LIMITATION: when two suppliers share a CIK (e.g. General Dynamics
    Information Technology and Electric Boat Corporation both link to GD's
    CIK 40533 -- two legal entities, one SEC filer), the 10-K document row
    attaches to only one of them (whichever this query returns first), not
    both. documents.supplier_id is a single FK, so there's no "and also
    relevant to" relationship today. Not fixed now because the actual
    consumer -- Day 4+ document retrieval -- doesn't exist yet to design the
    join against; worth revisiting there (e.g. resolving "documents for
    supplier X" via supplier_external_links.cik rather than documents.supplier_id
    directly) rather than guessing the right shape now."""
    with conn.cursor() as cur:
        cur.execute("SELECT supplier_id FROM supplier_external_links WHERE cik = %s LIMIT 1", (str(cik),))
        row = cur.fetchone()
    return row[0] if row else None


def _record_document(conn, cik: int, payload: dict) -> None:
    html = payload.get("html", "")
    sha256 = hashlib.sha256(html.encode("utf-8")).hexdigest()
    supplier_id = _supplier_id_for_cik(conn, cik)
    if supplier_id is None:
        logger.warning("no supplier linked to CIK=%s -- run link_sec_suppliers first", cik)
        return
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO documents (supplier_id, document_type, source_url, sha256)
            SELECT %s, '10-K', %s, %s
            WHERE NOT EXISTS (SELECT 1 FROM documents WHERE sha256 = %s)
            """,
            (supplier_id, payload.get("document_url"), sha256, sha256),
        )


def run(links_path: str = "config/sec_links.yaml") -> dict:
    ciks = load_ciks(links_path)
    connector = SECEdgarConnector()
    conn = psycopg.connect(settings.database_url, autocommit=True)

    def on_record(record):
        payload = record.payload
        if "accession_number" in payload and "html" in payload:  # a 10-K document, not the submissions list
            _record_document(conn, payload["cik"], payload)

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
