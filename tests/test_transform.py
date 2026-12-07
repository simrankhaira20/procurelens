"""Integration tests against the live Postgres container for the USAspending
transform step. Covers correct potential_value/obligated_value mapping,
UEI-based entity resolution (same UEI -> same supplier, never merged across
different UEIs), malformed/missing-field handling, and per-record transaction
isolation (PRIORITY 5)."""

import pytest
from psycopg.types.json import Json

from connectors.base import RawRecord
from pipeline import transform
from pipeline.transform import SkippedRecord

SOURCE = "test_transform_source"


def _insert_raw(conn, source_record_id: str, payload: dict) -> int:
    # content_hash computed the same way the real connector does it, so a
    # changed payload actually produces a different hash (the whole point
    # of the unique constraint this exercises in test_run_processes_only_...).
    content_hash = RawRecord(source_record_id=source_record_id, payload=payload).content_hash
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


def _award_payload(award_id, uei, name, agency_name="Department of Defense", agency_code="097", **overrides):
    payload = {
        "generated_unique_award_id": award_id,
        "recipient": {"recipient_uei": uei, "recipient_name": name},
        "awarding_agency": {"toptier_agency": {"name": agency_name, "code": agency_code}},
        "naics_hierarchy": {"base_code": {"code": "541512"}},
        "psc_hierarchy": {"base_code": {"code": "D302"}},
        "description": "TEST CONTRACT",
        "base_and_all_options": 1000.0,
        "total_obligation": 400.0,
        "period_of_performance": {"start_date": "2024-01-01", "end_date": "2025-01-01"},
        "date_signed": "2024-01-01",
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def cleanup(db_conn):
    yield
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM contracts WHERE source_award_id LIKE 'TEST-%'")
        cur.execute("DELETE FROM suppliers WHERE uei LIKE 'TESTUEI%'")
        cur.execute("DELETE FROM agencies WHERE agency_code = 'TEST-097'")
        cur.execute("DELETE FROM raw_records WHERE source_name = %s", (SOURCE,))


def test_potential_and_obligated_value_are_mapped_to_distinct_columns(db_conn, cleanup):
    raw_id = _insert_raw(
        db_conn, "TEST-1",
        _award_payload("TEST-AWARD-1", "TESTUEI001", "TEST SUPPLIER ONE"),
    )
    assert transform.transform_contract(db_conn, raw_id, _award_payload("TEST-AWARD-1", "TESTUEI001", "TEST SUPPLIER ONE"))

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT potential_value, obligated_value FROM contracts WHERE source_award_id = 'TEST-AWARD-1'"
        )
        potential, obligated = cur.fetchone()
    assert float(potential) == 1000.0
    assert float(obligated) == 400.0
    assert potential != obligated


def test_same_uei_resolves_to_same_supplier(db_conn, cleanup):
    p1 = _award_payload("TEST-AWARD-2", "TESTUEI002", "ACME CORP")
    p2 = _award_payload("TEST-AWARD-3", "TESTUEI002", "ACME CORP")  # same UEI, second contract
    transform.transform_contract(db_conn, _insert_raw(db_conn, "TEST-2", p1), p1)
    transform.transform_contract(db_conn, _insert_raw(db_conn, "TEST-3", p2), p2)

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(DISTINCT supplier_id) FROM suppliers WHERE uei = 'TESTUEI002'")
        (count,) = cur.fetchone()
    assert count == 1

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT count(DISTINCT supplier_id) FROM contracts "
            "WHERE source_award_id IN ('TEST-AWARD-2', 'TEST-AWARD-3')"
        )
        (distinct_suppliers,) = cur.fetchone()
    assert distinct_suppliers == 1


def test_different_uei_same_name_are_not_merged(db_conn, cleanup):
    """Regression for the exact real-world case this dataset surfaced: two
    distinct UEIs both legally named 'BOOZ ALLEN HAMILTON INC'. Different UEI
    must mean different supplier rows -- no silent merging on name alone."""
    p1 = _award_payload("TEST-AWARD-4", "TESTUEI004A", "SAME NAME CORP")
    p2 = _award_payload("TEST-AWARD-5", "TESTUEI004B", "SAME NAME CORP")
    transform.transform_contract(db_conn, _insert_raw(db_conn, "TEST-4", p1), p1)
    transform.transform_contract(db_conn, _insert_raw(db_conn, "TEST-5", p2), p2)

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM suppliers WHERE uei IN ('TESTUEI004A', 'TESTUEI004B')"
        )
        (count,) = cur.fetchone()
    assert count == 2
    # cleanup fixture deletes contracts before suppliers (FK order) -- no manual delete here.


def test_missing_recipient_uei_raises_skipped_record(db_conn, cleanup):
    bad_payload = _award_payload("TEST-AWARD-6", "TESTUEI006", "WHATEVER")
    bad_payload["recipient"] = {"recipient_name": "NO UEI HERE"}  # uei missing
    raw_id = _insert_raw(db_conn, "TEST-6", bad_payload)

    with pytest.raises(SkippedRecord):
        transform.transform_contract(db_conn, raw_id, bad_payload)

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM contracts WHERE source_award_id = 'TEST-AWARD-6'")
        (count,) = cur.fetchone()
    assert count == 0


def test_missing_awarding_agency_raises_skipped_record(db_conn, cleanup):
    bad_payload = _award_payload("TEST-AWARD-7", "TESTUEI007", "SOME SUPPLIER")
    bad_payload["awarding_agency"] = {}
    raw_id = _insert_raw(db_conn, "TEST-7", bad_payload)

    with pytest.raises(SkippedRecord):
        transform.transform_contract(db_conn, raw_id, bad_payload)


def test_run_processes_only_latest_version_of_changed_payload(db_conn, cleanup):
    """raw_records is append-only -- if the same award's payload changed
    between runs, transform must use the LATEST version, not double-count."""
    old = _award_payload("TEST-AWARD-8", "TESTUEI008", "SUPPLIER X", total_obligation=100.0)
    new = _award_payload("TEST-AWARD-8", "TESTUEI008", "SUPPLIER X", total_obligation=999.0)
    _insert_raw(db_conn, "TEST-AWARD-8", old)
    _insert_raw(db_conn, "TEST-AWARD-8", new)  # same source_record_id, changed payload, later retrieved_at

    result = transform.run(source_name=SOURCE)

    with db_conn.cursor() as cur:
        cur.execute("SELECT obligated_value FROM contracts WHERE source_award_id = 'TEST-AWARD-8'")
        (obligated,) = cur.fetchone()
    assert float(obligated) == 999.0
    assert result["transformed"] >= 1


# --- PRIORITY 5: resilience to malformed records -----------------------------

def test_run_counts_malformed_date_as_failed_not_skipped(db_conn, cleanup):
    bad = _award_payload("TEST-AWARD-9", "TESTUEI009", "BAD DATE CO", date_signed="NOT-A-DATE")
    _insert_raw(db_conn, "TEST-9", bad)

    result = transform.run(source_name=SOURCE)

    assert result["failed"] >= 1
    assert any(f["source_record_id"] == "TEST-9" for f in result["failures"])
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM contracts WHERE source_award_id = 'TEST-AWARD-9'")
        (count,) = cur.fetchone()
    assert count == 0


def test_run_counts_invalid_monetary_value_as_failed(db_conn, cleanup):
    bad = _award_payload("TEST-AWARD-10", "TESTUEI010", "BAD MONEY CO", base_and_all_options="not-a-number")
    _insert_raw(db_conn, "TEST-10", bad)

    result = transform.run(source_name=SOURCE)

    assert result["failed"] >= 1
    assert any(f["source_record_id"] == "TEST-10" for f in result["failures"])


def test_run_continues_processing_valid_records_after_a_failure(db_conn, cleanup):
    """A malformed record anywhere in the batch must not prevent a
    perfectly-valid record (inserted before OR after it) from being
    transformed."""
    bad = _award_payload("TEST-AWARD-11", "TESTUEI011", "BAD CO", date_signed="GARBAGE")
    good = _award_payload("TEST-AWARD-12", "TESTUEI012", "GOOD CO")
    _insert_raw(db_conn, "TEST-11", bad)
    _insert_raw(db_conn, "TEST-12", good)

    result = transform.run(source_name=SOURCE)

    assert result["failed"] >= 1
    assert result["transformed"] >= 1
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM contracts WHERE source_award_id = 'TEST-AWARD-12'")
        (count,) = cur.fetchone()
    assert count == 1  # the good record still landed despite the bad one failing


def test_failed_record_does_not_leave_a_partial_supplier_row(db_conn, cleanup):
    """The supplier upsert happens before the contract insert within the same
    per-record transaction -- if the contract insert then fails (bad date),
    the supplier upsert must roll back too, not persist as an orphan."""
    bad = _award_payload(
        "TEST-AWARD-13", "TESTUEI013ROLLBACK", "ROLLBACK CO", date_signed="NOT-A-REAL-DATE"
    )
    _insert_raw(db_conn, "TEST-13", bad)

    result = transform.run(source_name=SOURCE)

    assert result["failed"] >= 1
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM suppliers WHERE uei = 'TESTUEI013ROLLBACK'")
        (count,) = cur.fetchone()
    assert count == 0  # rolled back, not left dangling
