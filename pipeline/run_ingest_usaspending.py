"""CLI entrypoint: python -m pipeline.run_ingest_usaspending [--config PATH] [--max-awards-per-agency N]

All the real logic lives in connectors/usaspending.py (fetching) and
pipeline/ingest_runner.py (storage/bookkeeping, shared with SEC EDGAR).
"""

import argparse
import logging

import psycopg
import yaml

from config.logging import configure_logging
from config.settings import settings
from connectors.usaspending import USASpendingConnector
from pipeline.ingest_runner import run_ingestion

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
    try:
        return run_ingestion(
            conn, connector, cfg, cfg["time_period"]["start_date"], cfg["time_period"]["end_date"]
        )
    finally:
        conn.close()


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
