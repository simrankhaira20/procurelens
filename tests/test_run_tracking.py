"""Integration tests against the live Postgres container for ingestion_runs
bookkeeping -- the application-owned pipeline monitoring, not Airflow's metadata."""

from pipeline.run_tracking import finish_run, start_run


def test_run_with_no_failures_is_success(db_conn, clean_test_source):
    run_id = start_run(db_conn, "test_source", "2023-01-01", "2023-12-31", {"foo": "bar"})
    status = finish_run(db_conn, run_id, records_fetched=10, records_failed=0, errors=[])
    assert status == "success"

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT status, records_fetched, records_failed FROM ingestion_runs WHERE run_id = %s",
            (run_id,),
        )
        row = cur.fetchone()
    assert row == ("success", 10, 0)


def test_run_with_some_failures_is_partial(db_conn, clean_test_source):
    run_id = start_run(db_conn, "test_source", None, None, {})
    status = finish_run(
        db_conn, run_id, records_fetched=10, records_failed=3, errors=[{"error": "boom"}]
    )
    assert status == "partial"


def test_run_with_only_failures_is_failed(db_conn, clean_test_source):
    run_id = start_run(db_conn, "test_source", None, None, {})
    status = finish_run(
        db_conn, run_id, records_fetched=0, records_failed=5, errors=[{"error": "total outage"}]
    )
    assert status == "failed"


def test_aborted_run_is_failed_even_with_zero_counts(db_conn, clean_test_source):
    """Regression test: a connector that raises before yielding anything must
    not be recorded as a trivially successful run (fetched=0, failed=0,
    status=success) -- caught by a real 400 from the live API during Day 2."""
    run_id = start_run(db_conn, "test_source", None, None, {})
    status = finish_run(
        db_conn, run_id, records_fetched=0, records_failed=0, errors=[{"error": "400 bad request"}],
        aborted=True,
    )
    assert status == "failed"

    with db_conn.cursor() as cur:
        cur.execute("SELECT status FROM ingestion_runs WHERE run_id = %s", (run_id,))
        (db_status,) = cur.fetchone()
    assert db_status == "failed"


def test_config_snapshot_is_preserved_verbatim(db_conn, clean_test_source):
    cfg = {"naics_codes": ["541512"], "max_awards_per_agency": 500}
    run_id = start_run(db_conn, "test_source", "2023-01-01", "2025-09-30", cfg)
    with db_conn.cursor() as cur:
        cur.execute("SELECT config_snapshot FROM ingestion_runs WHERE run_id = %s", (run_id,))
        (snapshot,) = cur.fetchone()
    assert snapshot == cfg
