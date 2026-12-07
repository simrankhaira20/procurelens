"""Transforms raw USAspending award payloads into the structured suppliers/
agencies/contracts model. Entity resolution here is UEI exact match only --
same UEI = same supplier, full confidence, no fuzzy matching. Different UEIs
are never merged even when names look similar (e.g. this dataset has two
distinct UEIs both legally named "BOOZ ALLEN HAMILTON INC" and two for
"RAYTHEON COMPANY" -- each stays its own supplier row; see config/sec_links.yaml
for how/whether each is linked to a public SEC filer).

Each record is processed in its own transaction (via conn.transaction(), which
works even though the connection is otherwise in autocommit mode): a failure
partway through one record's supplier/agency/contract writes rolls back only
that record, not the whole run, and never leaves a half-written row behind.
Two distinct failure buckets are tracked:
  - `skipped`: a required business field is missing (recipient UEI, agency,
    award ID) -- expected, validated, not an exception.
  - `failed`: an unexpected exception (malformed date, bad numeric value,
    unexpected payload shape, DB error) -- logged with both the raw_record_id
    and source_record_id, and does not stop subsequent records.
"""

import logging

import psycopg

from config.logging import configure_logging
from config.settings import settings

logger = logging.getLogger(__name__)


class SkippedRecord(Exception):
    """Raised internally for a record missing a required business field --
    caught and counted as `skipped`, never as `failed`."""


def _latest_raw_records(conn, source_name: str):
    """One row per source_record_id: the most recently retrieved payload.
    raw_records is append-only, so a record can have more than one row if
    its payload changed between ingestion runs -- transform always works
    from the latest version."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT ON (source_record_id) id, source_record_id, payload
            FROM raw_records
            WHERE source_name = %s
            ORDER BY source_record_id, retrieved_at DESC
            """,
            (source_name,),
        )
        return cur.fetchall()


def upsert_agency(conn, name: str, agency_code: str) -> str:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO agencies (name, agency_code)
            VALUES (%s, %s)
            ON CONFLICT (agency_code) DO UPDATE SET name = EXCLUDED.name
            RETURNING agency_id
            """,
            (name, agency_code),
        )
        return cur.fetchone()[0]


def upsert_supplier(conn, canonical_name: str, uei: str) -> str:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO suppliers (canonical_name, uei)
            VALUES (%s, %s)
            ON CONFLICT (uei) DO UPDATE SET canonical_name = EXCLUDED.canonical_name, updated_at = now()
            RETURNING supplier_id
            """,
            (canonical_name, uei),
        )
        return cur.fetchone()[0]


def transform_contract(conn, raw_id: int, payload: dict) -> bool:
    """Writes one contract (+ its supplier/agency) inside the caller's
    transaction. Returns True if written. Raises SkippedRecord for a missing
    required field (caught by run() and counted as `skipped`); any other
    exception (malformed date, bad numeric, DB error, ...) propagates and is
    counted as `failed` by run()."""
    recipient = payload.get("recipient") or {}
    uei = recipient.get("recipient_uei")
    name = recipient.get("recipient_name")
    if not uei or not name:
        raise SkippedRecord(f"raw_record id={raw_id}: missing recipient UEI/name")

    awarding = payload.get("awarding_agency") or {}
    toptier = awarding.get("toptier_agency") or {}
    agency_name = toptier.get("name")
    agency_code = toptier.get("code")
    if not agency_name or not agency_code:
        raise SkippedRecord(f"raw_record id={raw_id}: missing awarding agency")

    source_award_id = payload.get("generated_unique_award_id")
    if not source_award_id:
        raise SkippedRecord(f"raw_record id={raw_id}: missing generated_unique_award_id")

    naics = (payload.get("naics_hierarchy") or {}).get("base_code", {}).get("code")
    psc = (payload.get("psc_hierarchy") or {}).get("base_code", {}).get("code")
    pop = payload.get("period_of_performance") or {}

    supplier_id = upsert_supplier(conn, name, uei)
    agency_id = upsert_agency(conn, agency_name, agency_code)

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO contracts (
                source_award_id, supplier_id, agency_id, naics_code, psc_code,
                description, potential_value, obligated_value,
                period_start, period_end, award_date, source_record_id
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (source_award_id) DO UPDATE SET
                supplier_id = EXCLUDED.supplier_id,
                agency_id = EXCLUDED.agency_id,
                naics_code = EXCLUDED.naics_code,
                psc_code = EXCLUDED.psc_code,
                description = EXCLUDED.description,
                potential_value = EXCLUDED.potential_value,
                obligated_value = EXCLUDED.obligated_value,
                period_start = EXCLUDED.period_start,
                period_end = EXCLUDED.period_end,
                award_date = EXCLUDED.award_date,
                source_record_id = EXCLUDED.source_record_id
            """,
            (
                source_award_id, supplier_id, agency_id, naics, psc,
                payload.get("description"),
                payload.get("base_and_all_options"),   # potential_value: the ceiling, not revenue
                payload.get("total_obligation"),        # obligated_value: committed, not cash received
                pop.get("start_date"), pop.get("end_date"),
                payload.get("date_signed"),
                raw_id,
            ),
        )
    return True


def run(source_name: str = "usaspending") -> dict:
    conn = psycopg.connect(settings.database_url, autocommit=True)
    rows = _latest_raw_records(conn, source_name)
    transformed = 0
    skipped = 0
    failed = 0
    failures = []
    try:
        for raw_id, source_record_id, payload in rows:
            try:
                with conn.transaction():
                    transform_contract(conn, raw_id, payload)
                transformed += 1
            except SkippedRecord as exc:
                skipped += 1
                logger.warning(str(exc))
            except Exception as exc:
                failed += 1
                logger.error(
                    "failed to transform raw_record id=%s source_record_id=%s: %s",
                    raw_id, source_record_id, exc,
                )
                failures.append({"raw_record_id": raw_id, "source_record_id": source_record_id, "error": str(exc)})
    finally:
        conn.close()
    logger.info(
        "transform complete: %d written, %d skipped, %d failed", transformed, skipped, failed
    )
    return {"transformed": transformed, "skipped": skipped, "failed": failed, "failures": failures}


def main():
    configure_logging()
    run()


if __name__ == "__main__":
    main()
