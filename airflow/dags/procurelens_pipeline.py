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
itself would accept this DAG. Do not claim runtime verification unless
Airflow was actually installed and `airflow dags test`/`airflow dags
list` was actually run.

Portability (Consolidated Days 6-9 pass, item 8): no machine-specific
absolute path is hardcoded here. The project root is resolved as:
  1. the PROCURELENS_HOME environment variable, if set, else
  2. this file's own location on disk -- airflow/dags/procurelens_pipeline.py,
     so the project root is two directories up.
Either way, the resolved root must actually contain a `.venv/bin/python`
and the project's own `.env` (loaded automatically by python-dotenv's
load_dotenv(), called from config/settings.py, since each task command
`cd`s into that root before running).

EXECUTION ENVIRONMENT THIS ASSUMES: the Airflow worker process that
actually executes these BashOperator tasks must have the full ProcureLens
repository checked out, its `.venv` already created (`python -m venv
.venv && pip install -r requirements.txt`), its `.env` present, and
network access to the PostgreSQL instance named by DATABASE_URL --
whether that's the same host as the scheduler or not. With the default
LocalExecutor (a single machine), the scheduler and worker share a
filesystem, so PROCURELENS_HOME (or this file's own path) is sufficient.
With a distributed executor (CeleryExecutor, KubernetesExecutor, ...),
workers do NOT automatically share the scheduler's filesystem -- the
repo/venv/.env would need to be baked into the worker image or mounted
via a shared volume, and PROCURELENS_HOME set to wherever that lands on
the worker. This DAG does not attempt to handle that distribution itself
(e.g. via a Docker/Kubernetes operator) -- that's a real Airflow
deployment decision, out of scope for this optional, structurally-tested
item.

Run it for real (once `pip install apache-airflow` has been done):
    airflow dags test procurelens_pipeline 2024-01-01
"""

import os
import shlex
from datetime import datetime, timedelta
from pathlib import Path

from airflow import DAG
from airflow.operators.bash import BashOperator


def _resolve_project_root() -> Path:
    env_override = os.environ.get("PROCURELENS_HOME")
    if env_override:
        return Path(env_override).resolve()
    # This file lives at <project_root>/airflow/dags/procurelens_pipeline.py.
    return Path(__file__).resolve().parents[2]


PROJECT_ROOT = _resolve_project_root()
VENV_PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"


def _task_command(module: str) -> str:
    """Builds one task's shell command with every filesystem path safely
    quoted (shlex.quote) -- the project root can contain spaces or other
    shell-meaningful characters depending on where it's checked out.
    Uses the venv's own python executable directly rather than `source
    .venv/bin/activate` -- more portable across the shells BashOperator
    might invoke with, and avoids depending on the activate script's
    (bash/zsh-specific) syntax."""
    return f"cd {shlex.quote(str(PROJECT_ROOT))} && {shlex.quote(str(VENV_PYTHON))} -m {module}"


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
        bash_command=_task_command("pipeline.run_ingest_usaspending"),
    )

    ingest_sec_edgar = BashOperator(
        task_id="ingest_sec_edgar",
        bash_command=_task_command("pipeline.run_ingest_sec_edgar"),
    )

    process_documents = BashOperator(
        task_id="process_documents",
        bash_command=_task_command("pipeline.run_process_documents"),
    )

    extract_facts = BashOperator(
        task_id="extract_facts",
        bash_command=_task_command("pipeline.run_fact_extraction"),
    )

    # SEC EDGAR documents must exist (and be chunked+embedded) before fact
    # extraction can pick a source chunk; USAspending ingestion is
    # independent of the document side, so it can run in parallel with it.
    ingest_sec_edgar >> process_documents >> extract_facts
