"""Integration tests against the live Postgres container for applying
UEI -> CIK links. Confirms the "manual, controlled matching, never silent"
requirement: a link only happens when a supplier already exists for that
UEI, and nothing is auto-merged or guessed."""

import pytest
import yaml

from pipeline import link_sec_suppliers


@pytest.fixture
def cleanup(db_conn):
    yield
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM supplier_external_links WHERE cik IN ('999001', '999002')")
        cur.execute("DELETE FROM suppliers WHERE uei = 'LINKTESTUEI01'")


@pytest.fixture
def links_file(tmp_path):
    def _write(links):
        path = tmp_path / "links.yaml"
        path.write_text(yaml.dump({"links": links}))
        return str(path)

    return _write


def test_links_existing_supplier_by_uei(db_conn, cleanup, links_file):
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES (%s, %s)",
            ("Link Test Supplier", "LINKTESTUEI01"),
        )

    path = links_file([{"uei": "LINKTESTUEI01", "cik": 999001, "company_name": "Test Public Co"}])
    result = link_sec_suppliers.run(path)

    assert result == {"linked": 1, "skipped": 0}
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT sel.cik, sel.match_method FROM supplier_external_links sel "
            "JOIN suppliers s ON s.supplier_id = sel.supplier_id WHERE s.uei = 'LINKTESTUEI01'"
        )
        cik, match_method = cur.fetchone()
    assert cik == "999001"
    assert match_method == "manual"


def test_skips_link_when_no_supplier_exists_yet(db_conn, cleanup, links_file):
    """No supplier for this UEI -- must be skipped, not fabricated."""
    path = links_file([{"uei": "NONEXISTENT-UEI", "cik": 999002, "company_name": "Ghost Co"}])
    result = link_sec_suppliers.run(path)
    assert result == {"linked": 0, "skipped": 1}


def test_rerunning_is_idempotent(db_conn, cleanup, links_file):
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES (%s, %s)",
            ("Link Test Supplier", "LINKTESTUEI01"),
        )
    path = links_file([{"uei": "LINKTESTUEI01", "cik": 999001, "company_name": "Test Public Co"}])

    link_sec_suppliers.run(path)
    link_sec_suppliers.run(path)  # re-run should not create a duplicate row

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM supplier_external_links WHERE cik = '999001'")
        (count,) = cur.fetchone()
    assert count == 1
