"""ingestion_runs bookkeeping, shared by every connector's CLI entrypoint. This is
the application-owned monitoring the brief asked for -- not a query against
Airflow's internal metadata tables.
"""

import logging
import uuid
from typing import List, Optional

from psycopg.types.json import Json

logger = logging.getLogger(__name__)

MAX_SAMPLED_ERRORS = 20


def start_run(
    conn, source_name: str, window_start: Optional[str], window_end: Optional[str], config_snapshot: dict
) -> str:
    run_id = str(uuid.uuid4())
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO ingestion_runs (run_id, source_name, window_start, window_end, status, config_snapshot)
            VALUES (%s, %s, %s, %s, 'running', %s)
            """,
            (run_id, source_name, window_start, window_end, Json(config_snapshot)),
        )
    return run_id


def finish_run(
    conn, run_id: str, records_fetched: int, records_failed: int, errors: List[dict], aborted: bool = False
) -> str:
    """`aborted` marks a run that raised an unhandled exception outside the
    per-record error handling -- e.g. the connector itself failed before
    yielding anything. Without it, a 0-fetched/0-failed crash would otherwise
    read as a clean, trivially successful run, which is a worse lie than
    just saying nothing happened."""
    if aborted:
        status = "failed"
    elif records_fetched == 0 and records_failed > 0:
        status = "failed"
    elif records_failed > 0:
        status = "partial"
    else:
        status = "success"

    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE ingestion_runs
            SET status = %s, finished_at = now(), records_fetched = %s, records_failed = %s, errors = %s
            WHERE run_id = %s
            """,
            (status, records_fetched, records_failed, Json(errors[:MAX_SAMPLED_ERRORS]), run_id),
        )
    logger.info(
        "run %s finished: status=%s fetched=%d failed=%d", run_id, status, records_fetched, records_failed
    )
    return status
