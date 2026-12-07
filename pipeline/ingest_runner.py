"""Shared orchestration loop for every connector's CLI entrypoint: fetch ->
idempotent store -> run tracking. Extracted on Day 3 once a second connector
made the duplication in Day 2's run_ingest_usaspending.py obvious -- this is
the natural conclusion of "shared connector interface", not a new framework.

Handles two kinds of trouble a connector can report, distinctly:
  - FetchFailure: the connector itself failed to fetch a specific record
    (counted as a failure immediately, never stored).
  - an exception from insert_raw_record/on_record: the record WAS fetched
    successfully but something went wrong storing it (also counted as a
    failure, with the record's own source_record_id attached).

`on_record(record, raw_record_id)` is an optional hook for connector-specific
side effects beyond raw storage (e.g. SEC EDGAR also writing a `documents`
row per 10-K fetched, linked to the raw_record_id that was just persisted).
"""

import logging
from typing import Callable, Optional

from connectors.base import FetchFailure
from pipeline.raw_store import insert_raw_record
from pipeline.run_tracking import finish_run, start_run

logger = logging.getLogger(__name__)


def run_ingestion(
    conn,
    connector,
    run_config: dict,
    window_start: Optional[str] = None,
    window_end: Optional[str] = None,
    on_record: Optional[Callable] = None,
) -> dict:
    run_id = start_run(conn, connector.source_name, window_start, window_end, run_config)

    fetched = 0
    inserted = 0
    fetch_failures = 0   # connector couldn't retrieve the record at all
    storage_failures = 0  # record WAS fetched, but storing it (or on_record) failed
    errors = []
    abort_exc = None

    try:
        for item in connector.fetch(run_config):
            if isinstance(item, FetchFailure):
                # Never reached storage, so must not count toward `fetched`
                # (which represents records successfully retrieved).
                fetch_failures += 1
                errors.append({"source_record_id": item.source_record_id, "error": item.error})
                logger.warning("fetch failed for %s: %s", item.source_record_id, item.error)
                continue

            record = item
            fetched += 1
            try:
                raw_record_id, was_new = insert_raw_record(conn, connector.source_name, record, run_id=run_id)
                if was_new:
                    inserted += 1
                if on_record is not None:
                    on_record(record, raw_record_id)
            except Exception as exc:
                storage_failures += 1
                logger.exception("failed to store record %s", record.source_record_id)
                errors.append({"source_record_id": record.source_record_id, "error": str(exc)})
            if fetched % 100 == 0:
                logger.info("processed %d records so far", fetched)
    except Exception as exc:
        # Connector-level failure outside the per-record handling above (bad
        # request, auth error, ...) -- not a per-record failure. Must be an
        # aborted run, never a quiet "success".
        abort_exc = exc
        logger.exception("ingestion run aborted by an unhandled error")
        errors.append({"error": f"run aborted: {exc}"})
    finally:
        failed = fetch_failures + storage_failures
        status = finish_run(conn, run_id, fetched, failed, errors, aborted=abort_exc is not None)

    if abort_exc is not None:
        raise abort_exc

    deduped = fetched - inserted - storage_failures
    logger.info(
        "run complete: fetched=%d inserted=%d deduped=%d fetch_failures=%d storage_failures=%d status=%s",
        fetched, inserted, deduped, fetch_failures, storage_failures, status,
    )
    return {"run_id": run_id, "status": status, "fetched": fetched, "inserted": inserted, "failed": failed}
