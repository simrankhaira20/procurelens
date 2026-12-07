"""Applies the hand-curated UEI -> CIK links in config/sec_links.yaml to
supplier_external_links. Deliberately manual and small -- see that file and
the README for why an automated UEI<->CIK crosswalk isn't attempted.

Must run after transform.py: a supplier row has to exist (by UEI) before it
can be linked.
"""

import logging

import psycopg
import yaml

from config.logging import configure_logging
from config.settings import settings

logger = logging.getLogger(__name__)


def load_links(path: str) -> list:
    with open(path) as f:
        return yaml.safe_load(f)["links"]


def _supplier_id_for_uei(conn, uei: str):
    with conn.cursor() as cur:
        cur.execute("SELECT supplier_id FROM suppliers WHERE uei = %s", (uei,))
        row = cur.fetchone()
    return row[0] if row else None


def run(links_path: str = "config/sec_links.yaml") -> dict:
    links = load_links(links_path)
    conn = psycopg.connect(settings.database_url, autocommit=True)
    linked = 0
    skipped = 0
    try:
        for entry in links:
            uei = entry["uei"]
            cik = str(entry["cik"])
            supplier_id = _supplier_id_for_uei(conn, uei)
            if supplier_id is None:
                logger.warning(
                    "no supplier found for UEI=%s (%s) -- run transform.py first",
                    uei, entry.get("company_name"),
                )
                skipped += 1
                continue
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO supplier_external_links (supplier_id, cik, match_method, confidence)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (supplier_id, cik) DO NOTHING
                    """,
                    (supplier_id, cik, entry.get("match_method", "manual"), entry.get("confidence", 1.0)),
                )
            linked += 1
    finally:
        conn.close()
    logger.info("linked %d suppliers to SEC CIKs, skipped %d (no matching supplier yet)", linked, skipped)
    return {"linked": linked, "skipped": skipped}


def main():
    configure_logging()
    run()


if __name__ == "__main__":
    main()
