"""Day 8 (optional): one Airflow DAG wrapping ProcureLens's existing
pipeline/ CLI scripts -- no pipeline logic lives here, this only
orchestrates the same commands a human already runs by hand (see README
"Running the pipeline"). Every script is idempotent (proven live in Days
2-5: reruns produce 0 new raw_records rows, chunks are replaced not
duplicated, fact extraction only processes documents still missing
facts), so retries and reruns are safe.

NOT installed or run in this project's environment: apache-airflow
requires its own metadata database and a much heavier, version-pinned
install than the rest of this project's Python 3.9 venv carries for one
optional Day 8 item. This file is written to the real Airflow 2.x DAG
API and kept honest about that gap -- see README "Optional: MCP and
Airflow" for the install steps and a `airflow dags list`/`airflow dags
test` command to verify it for real once Airflow is installed. In this
repo it's verified the way code can be verified without the dependency:
a plain Python AST parse (tests/test_airflow_dag.py) that checks the
file is syntactically valid and that every expected task id and
dependency edge is present as written -- it does NOT prove Airflow
itself would accept this DAG.

Run it for real (once `pip install apache-airflow` has been done):
    airflow dags test procurelens_pipeline 2024-01-01
"""

from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.bash import BashOperator

PROJECT_ROOT = "/Users/simrankhaira/ai-market-intelligence"
VENV_ACTIVATE = f"source {PROJECT_ROOT}/.venv/bin/activate"

default_args = {
    "owner": "procurelens",
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
}

with DAG(
    dag_id="procurelens_pipeline",
    description="Ingest USAspending + SEC EDGAR, process documents, extract facts -- in dependency order.",
    default_args=default_args,
    schedule=None,  # manually triggered / on-demand, same as today's by-hand runs -- no fixed cadence decided yet
    start_date=datetime(2024, 1, 1),
    catchup=False,
    tags=["procurelens"],
) as dag:

    ingest_usaspending = BashOperator(
        task_id="ingest_usaspending",
        bash_command=f"cd {PROJECT_ROOT} && {VENV_ACTIVATE} && python -m pipeline.run_ingest_usaspending",
    )

    ingest_sec_edgar = BashOperator(
        task_id="ingest_sec_edgar",
        bash_command=f"cd {PROJECT_ROOT} && {VENV_ACTIVATE} && python -m pipeline.run_ingest_sec_edgar",
    )

    process_documents = BashOperator(
        task_id="process_documents",
        bash_command=f"cd {PROJECT_ROOT} && {VENV_ACTIVATE} && python -m pipeline.run_process_documents",
    )

    extract_facts = BashOperator(
        task_id="extract_facts",
        bash_command=f"cd {PROJECT_ROOT} && {VENV_ACTIVATE} && python -m pipeline.run_fact_extraction",
    )

    # SEC EDGAR documents must exist (and be chunked+embedded) before fact
    # extraction can pick a source chunk; USAspending ingestion is
    # independent of the document side, so it can run in parallel with it.
    ingest_sec_edgar >> process_documents >> extract_facts
