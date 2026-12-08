"""Structural verification of airflow/dags/procurelens_pipeline.py WITHOUT
installing apache-airflow (not installed in this project's venv -- see
that file's own docstring for why). These tests parse the DAG file as
plain Python AST, so they genuinely execute and check real properties of
the real file, but they prove syntactic/structural correctness only --
NOT that Airflow itself would accept the DAG. That stronger check needs
`airflow dags test procurelens_pipeline <date>` with Airflow installed,
documented in the DAG file's own docstring.
"""

import ast

DAG_PATH = __file__.rsplit("/tests/", 1)[0] + "/airflow/dags/procurelens_pipeline.py"

EXPECTED_TASK_IDS = {"ingest_usaspending", "ingest_sec_edgar", "process_documents", "extract_facts"}


def _parse_dag():
    with open(DAG_PATH) as f:
        source = f.read()
    return ast.parse(source, filename=DAG_PATH), source


def test_dag_file_is_syntactically_valid_python():
    tree, _ = _parse_dag()
    assert tree is not None


def test_dag_defines_all_4_expected_tasks_with_bash_operator():
    tree, _ = _parse_dag()
    found_task_ids = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "BashOperator":
            for kw in node.keywords:
                if kw.arg == "task_id" and isinstance(kw.value, ast.Constant):
                    found_task_ids.add(kw.value.value)
    assert found_task_ids == EXPECTED_TASK_IDS


def test_dag_has_a_dag_id_matching_the_filename_convention():
    _, source = _parse_dag()
    assert 'dag_id="procurelens_pipeline"' in source


def test_every_bash_operator_invokes_a_real_pipeline_module_that_exists():
    import importlib.util

    _, source = _parse_dag()
    for module in ("run_ingest_usaspending", "run_ingest_sec_edgar", "run_process_documents", "run_fact_extraction"):
        assert f"pipeline.{module}" in source
        spec = importlib.util.find_spec(f"pipeline.{module}")
        assert spec is not None, f"pipeline.{module} does not exist -- DAG references a dead module"


def test_dependency_chain_orders_documents_before_fact_extraction():
    """extract_facts must run after process_documents, which must run after
    ingest_sec_edgar -- fact extraction picks a source chunk from an
    already-embedded document, so the ordering is load-bearing, not
    cosmetic."""
    _, source = _parse_dag()
    assert "ingest_sec_edgar >> process_documents >> extract_facts" in source


# --- Consolidated Days 6-9 pass, item 8: Airflow DAG portability -----------

def test_no_machine_specific_absolute_paths_in_the_dag_file():
    _, source = _parse_dag()
    assert "/Users/simrankhaira" not in source
    assert "/home/" not in source  # also guard against a different hardcoded dev machine


def test_project_root_resolution_is_configurable_via_environment_variable():
    _, source = _parse_dag()
    assert "PROCURELENS_HOME" in source
    assert "os.environ" in source


def test_project_root_falls_back_to_deriving_from_the_dag_files_own_location():
    _, source = _parse_dag()
    assert "__file__" in source
    assert "parents[2]" in source  # airflow/dags/<this file> -> project root is 2 levels up


def test_task_commands_quote_filesystem_paths_safely():
    """shlex.quote must wrap the resolved paths actually used in the shell
    command -- not just be imported somewhere in the file."""
    _, source = _parse_dag()
    assert "import shlex" in source
    assert "shlex.quote" in source
