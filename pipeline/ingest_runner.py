"""Shared orchestration loop for every connector's CLI entrypoint: fetch ->
idempotent store -> run tracking. Extracted on Day 3 once a second connector
made the duplication in Day 2's run_ingest_usaspending.py obvious -- this is
the natural conclusion of "shared connector interface", not a new framework.

`on_record` is an optional hook for connector-specific side effects beyond
raw storage (e.g. SEC EDGAR also writing a `documents` row per 10-K fetched).
"""

import logging
from typing import Callable, Optional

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
    failed = 0
    errors = []
    abort_exc = None

    try:
        for record in connector.fetch(run_config):
            fetched += 1
            try:
                was_new = insert_raw_record(conn, connector.source_name, record, run_id=run_id)
                if was_new:
                    inserted += 1
                if on_record is not None:
                    on_record(record)
            except Exception as exc:
                failed += 1
                logger.exception("failed to store record %s", record.source_record_id)
                errors.append({"source_record_id": record.source_record_id, "error": str(exc)})
            if fetched % 100 == 0:
                logger.info("processed %d records (%d new, %d failed) so far", fetched, inserted, failed)
    except Exception as exc:
        # Connector-level failure (bad request, auth error, ...) -- not a
        # per-record failure. Must be an aborted run, never a quiet "success".
        abort_exc = exc
        logger.exception("ingestion run aborted by an unhandled error")
        errors.append({"error": f"run aborted: {exc}"})
    finally:
        status = finish_run(conn, run_id, fetched, failed, errors, aborted=abort_exc is not None)

    if abort_exc is not None:
        raise abort_exc

    deduped = fetched - inserted - failed
    logger.info(
        "run complete: fetched=%d inserted=%d deduped=%d failed=%d status=%s",
        fetched, inserted, deduped, failed, status,
    )
    return {"run_id": run_id, "status": status, "fetched": fetched, "inserted": inserted, "failed": failed}
