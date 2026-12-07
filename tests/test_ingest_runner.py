"""Integration tests against the live Postgres container for the shared
ingestion runner -- this is where PRIORITY 1's actual requirements get
proven: fetch failures are counted, run status reflects partial vs complete
failure correctly, and on_record receives a real raw_record_id.
"""

from typing import Iterator, Union

import pytest

from connectors.base import BaseConnector, FetchFailure, RawRecord
from pipeline.ingest_runner import run_ingestion

SOURCE = "test_ingest_runner_source"


class FakeConnector(BaseConnector):
    source_name = SOURCE

    def __init__(self, items):
        super().__init__()
        self._items = items

    def fetch(self, run_config: dict) -> Iterator[Union[RawRecord, FetchFailure]]:
        yield from self._items


@pytest.fixture
def cleanup(db_conn):
    yield
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM raw_records WHERE source_name = %s", (SOURCE,))
        cur.execute("DELETE FROM ingestion_runs WHERE source_name = %s", (SOURCE,))


def test_all_success_is_status_success(db_conn, cleanup):
    items = [RawRecord(source_record_id="A", payload={"i": 1}), RawRecord(source_record_id="B", payload={"i": 2})]
    result = run_ingestion(db_conn, FakeConnector(items), {})
    assert result["status"] == "success"
    assert result["fetched"] == 2
    assert result["inserted"] == 2
    assert result["failed"] == 0


def test_mixed_success_and_fetch_failure_is_partial(db_conn, cleanup):
    items = [
        RawRecord(source_record_id="A", payload={"i": 1}),
        FetchFailure(source_record_id="B", error="network blip"),
        RawRecord(source_record_id="C", payload={"i": 3}),
    ]
    result = run_ingestion(db_conn, FakeConnector(items), {})
    assert result["status"] == "partial"
    assert result["fetched"] == 2  # only the two RawRecords
    assert result["inserted"] == 2
    assert result["failed"] == 1

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT records_fetched, records_failed, errors FROM ingestion_runs WHERE run_id = %s",
            (result["run_id"],),
        )
        fetched, failed, errors = cur.fetchone()
    assert (fetched, failed) == (2, 1)
    assert errors[0]["source_record_id"] == "B"
    assert "network blip" in errors[0]["error"]


def test_all_fetch_failures_is_status_failed_not_success(db_conn, cleanup):
    """PRIORITY 1's sharpest requirement: a complete failure (zero records
    actually fetched) must be 'failed', never a quiet 'success'."""
    items = [
        FetchFailure(source_record_id="A", error="boom 1"),
        FetchFailure(source_record_id="B", error="boom 2"),
    ]
    result = run_ingestion(db_conn, FakeConnector(items), {})
    assert result["status"] == "failed"
    assert result["fetched"] == 0
    assert result["failed"] == 2

    with db_conn.cursor() as cur:
        cur.execute("SELECT status FROM ingestion_runs WHERE run_id = %s", (result["run_id"],))
        (db_status,) = cur.fetchone()
    assert db_status == "failed"


def test_on_record_receives_real_raw_record_id(db_conn, cleanup):
    seen = []

    def on_record(record, raw_record_id):
        seen.append((record.source_record_id, raw_record_id))

    items = [RawRecord(source_record_id="A", payload={"i": 1})]
    run_ingestion(db_conn, FakeConnector(items), {}, on_record=on_record)

    assert len(seen) == 1
    source_record_id, raw_record_id = seen[0]
    assert source_record_id == "A"
    assert raw_record_id is not None

    with db_conn.cursor() as cur:
        cur.execute("SELECT payload FROM raw_records WHERE id = %s", (raw_record_id,))
        (payload,) = cur.fetchone()
    assert payload == {"i": 1}
