"""Integration test for the full CLI orchestration (connector -> raw_store ->
run_tracking), against the live DB. The connector itself is monkeypatched so
this doesn't depend on live API responses or network timing."""

import pytest
import yaml

import pipeline.run_ingest_usaspending as run_module
from connectors.base import RawRecord

MINIMAL_CFG = {
    "usaspending": {
        "naics_codes": ["541512"],
        "agencies": ["Department of Defense"],
        "award_type_codes": ["A", "B", "C", "D"],
        "fiscal_years": [2024],
        "time_period": {"start_date": "2023-10-01", "end_date": "2024-09-30"},
        "max_awards_per_agency": 10,
        "sort": "Award Amount",
        "order": "desc",
    }
}


@pytest.fixture
def config_path(tmp_path):
    path = tmp_path / "test_slice.yaml"
    path.write_text(yaml.dump(MINIMAL_CFG))
    return str(path)


def test_run_records_success_for_clean_fetch(monkeypatch, config_path, db_conn, clean_test_source):
    records = [RawRecord(source_record_id=f"TEST-RUN-{i}", payload={"i": i}) for i in range(3)]
    monkeypatch.setattr(run_module.USASpendingConnector, "fetch", lambda self, cfg: iter(records))
    monkeypatch.setattr(run_module.USASpendingConnector, "source_name", "test_source")

    result = run_module.run(config_path)

    assert result["status"] == "success"
    assert result["fetched"] == 3
    assert result["inserted"] == 3


def test_run_marks_aborted_crash_as_failed_not_success(monkeypatch, config_path, db_conn, clean_test_source):
    """Regression test for the bug a live smoke run surfaced: a connector-level
    exception (e.g. a 400 from the API) must produce status='failed', not a
    quiet 'success' with fetched=0."""

    def exploding_fetch(self, cfg):
        raise RuntimeError("simulated 400 from the API")
        yield  # pragma: no cover -- makes this a generator, never reached

    monkeypatch.setattr(run_module.USASpendingConnector, "fetch", exploding_fetch)
    monkeypatch.setattr(run_module.USASpendingConnector, "source_name", "test_source")

    with pytest.raises(RuntimeError, match="simulated 400"):
        run_module.run(config_path)

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT status, records_fetched FROM ingestion_runs WHERE source_name = 'test_source' "
            "ORDER BY started_at DESC LIMIT 1"
        )
        status, fetched = cur.fetchone()
    assert status == "failed"
    assert fetched == 0
