"""Integration tests against the live Postgres container: proves idempotency is
actually enforced by the schema's unique constraint, not just by application code
that happens to behave today. Also proves raw_record_id is always populated,
even on a duplicate -- that's what PRIORITY 2's documents.raw_record_id FK relies on."""

from connectors.base import RawRecord
from pipeline.raw_store import insert_raw_record


def test_reinserting_identical_payload_is_a_noop(db_conn, clean_test_source):
    record = RawRecord(source_record_id="AWD-TEST-1", payload={"amount": 100, "agency": "DoD"})

    first = insert_raw_record(db_conn, "test_source", record)
    second = insert_raw_record(db_conn, "test_source", record)

    assert first.was_new is True
    assert second.was_new is False
    assert first.raw_record_id is not None
    assert second.raw_record_id == first.raw_record_id  # same underlying row

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM raw_records WHERE source_name = %s AND source_record_id = %s",
            ("test_source", "AWD-TEST-1"),
        )
        (count,) = cur.fetchone()
    assert count == 1


def test_changed_payload_for_same_record_id_creates_new_row(db_conn, clean_test_source):
    """A contract modification changes the award's payload but not its ID --
    the append-only design means this is a second row, not an overwrite."""
    before = RawRecord(source_record_id="AWD-TEST-2", payload={"obligated_value": 1000})
    after = RawRecord(source_record_id="AWD-TEST-2", payload={"obligated_value": 2000})

    r1 = insert_raw_record(db_conn, "test_source", before)
    r2 = insert_raw_record(db_conn, "test_source", after)
    assert r1.was_new is True
    assert r2.was_new is True
    assert r1.raw_record_id != r2.raw_record_id

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM raw_records WHERE source_name = %s AND source_record_id = %s",
            ("test_source", "AWD-TEST-2"),
        )
        (count,) = cur.fetchone()
    assert count == 2


def test_same_record_id_different_source_does_not_collide(db_conn, clean_test_source):
    """source_record_id is only unique per source_name -- two different sources
    reusing the same ID scheme must not be treated as the same record."""
    record = RawRecord(source_record_id="SHARED-ID", payload={"x": 1})
    assert insert_raw_record(db_conn, "test_source", record).was_new is True
    assert insert_raw_record(db_conn, "another_test_source", record).was_new is True

    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM raw_records WHERE source_name = 'another_test_source'")
