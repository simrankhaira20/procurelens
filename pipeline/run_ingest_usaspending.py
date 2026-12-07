"""CLI entrypoint: python -m pipeline.run_ingest_usaspending [--config PATH] [--max-awards-per-agency N]

Thin orchestrator -- all the real logic lives in connectors/usaspending.py
(fetching) and pipeline/raw_store.py + pipeline/run_tracking.py (storage/bookkeeping,
both reused as-is by the SEC EDGAR connector).
"""

import argparse
import logging

import psycopg
import yaml

from config.logging import configure_logging
from config.settings import settings
from connectors.usaspending import USASpendingConnector
from pipeline.raw_store import insert_raw_record
from pipeline.run_tracking import finish_run, start_run

logger = logging.getLogger(__name__)


def load_config(path: str) -> dict:
    with open(path) as f:
        full = yaml.safe_load(f)
    return full["usaspending"]


def run(config_path: str, max_awards_per_agency_override: int = None) -> dict:
    cfg = load_config(config_path)
    if max_awards_per_agency_override is not None:
        cfg["max_awards_per_agency"] = max_awards_per_agency_override

    connector = USASpendingConnector()
    conn = psycopg.connect(settings.database_url, autocommit=True)

    run_id = start_run(
        conn,
        connector.source_name,
        cfg["time_period"]["start_date"],
        cfg["time_period"]["end_date"],
        cfg,
    )

    fetched = 0
    inserted = 0
    failed = 0
    errors = []
    abort_exc = None

    try:
        for record in connector.fetch(cfg):
            fetched += 1
            try:
                if insert_raw_record(conn, connector.source_name, record, run_id=run_id):
                    inserted += 1
            except Exception as exc:
                failed += 1
                logger.exception("failed to store record %s", record.source_record_id)
                errors.append({"source_record_id": record.source_record_id, "error": str(exc)})
            if fetched % 100 == 0:
                logger.info("processed %d records (%d new, %d failed) so far", fetched, inserted, failed)
    except Exception as exc:
        # The connector itself blew up (bad request, auth failure, etc.) -- not a
        # per-record failure. Record it as an aborted run, not a quiet "success".
        abort_exc = exc
        logger.exception("ingestion run aborted by an unhandled error")
        errors.append({"error": f"run aborted: {exc}"})
    finally:
        status = finish_run(conn, run_id, fetched, failed, errors, aborted=abort_exc is not None)
        conn.close()

    if abort_exc is not None:
        raise abort_exc

    deduped = fetched - inserted - failed
    logger.info(
        "run complete: fetched=%d inserted=%d deduped=%d failed=%d status=%s",
        fetched, inserted, deduped, failed, status,
    )
    return {"run_id": run_id, "status": status, "fetched": fetched, "inserted": inserted, "failed": failed}


def main():
    parser = argparse.ArgumentParser(description="Ingest USAspending awards into raw_records")
    parser.add_argument("--config", default="config/demo_slice.yaml")
    parser.add_argument(
        "--max-awards-per-agency",
        type=int,
        default=None,
        help="Override the YAML cap -- useful for a fast dev smoke run",
    )
    args = parser.parse_args()
    configure_logging()
    run(args.config, args.max_awards_per_agency)


if __name__ == "__main__":
    main()
