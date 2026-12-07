"""Integration tests against the live Postgres container for:
  PRIORITY 2 -- documents.raw_record_id traceability and hash-based
               idempotency (safe to rerun).
  PRIORITY 3 -- a CIK shared by two supplier records resolves the same
               document for both, with no duplicate document row.

The SEC EDGAR connector is replaced with a fake yielding controlled records --
no live network calls -- but run_ingest_sec_edgar.run() and the DB writes it
performs are all real.
"""

import yaml
import pytest

import pipeline.run_ingest_sec_edgar as run_module
from connectors.base import RawRecord
from pipeline.document_queries import documents_for_supplier

TEST_CIK = 900001
ACCESSION = "TEST-ACCESSION-900001"


class _FakeSecEdgarConnector:
    source_name = "sec_edgar"

    def fetch(self, run_config):
        yield RawRecord(source_record_id=f"CIK{TEST_CIK}_submissions", payload={"filings": {}})
        yield RawRecord(
            source_record_id=ACCESSION,
            payload={
                "cik": TEST_CIK,
                "accession_number": ACCESSION,
                "filing_date": "2024-01-01",
                "document_url": "https://example.test/fake-10k.htm",
                "html": "<html>fake 10-K content for test</html>",
            },
        )


@pytest.fixture
def links_path(tmp_path):
    path = tmp_path / "test_sec_links.yaml"
    path.write_text(yaml.dump({"links": [{"uei": "unused", "cik": TEST_CIK, "company_name": "Test Co"}]}))
    return str(path)


@pytest.fixture
def two_suppliers_sharing_a_cik(db_conn):
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('Doc Test Supplier One', 'DOCTESTUEI1') "
            "RETURNING supplier_id"
        )
        supplier_1 = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('Doc Test Supplier Two', 'DOCTESTUEI2') "
            "RETURNING supplier_id"
        )
        supplier_2 = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO supplier_external_links (supplier_id, cik, match_method, confidence) VALUES "
            "(%s, %s, 'manual', 1.0), (%s, %s, 'manual', 1.0)",
            (supplier_1, str(TEST_CIK), supplier_2, str(TEST_CIK)),
        )
    yield {"supplier_1": supplier_1, "supplier_2": supplier_2}

    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM documents WHERE cik = %s", (str(TEST_CIK),))
        # Scoped to this test's own records only -- never a blanket delete on
        # source_name='sec_edgar', which would wipe the real demo data.
        cur.execute(
            "DELETE FROM raw_records WHERE source_name = 'sec_edgar' AND "
            "(source_record_id = %s OR source_record_id = %s)",
            (f"CIK{TEST_CIK}_submissions", ACCESSION),
        )
        cur.execute(
            "DELETE FROM ingestion_runs WHERE source_name = 'sec_edgar' AND "
            "config_snapshot->'ciks' @> %s::jsonb",
            (f"[{TEST_CIK}]",),
        )
        cur.execute("DELETE FROM supplier_external_links WHERE cik = %s", (str(TEST_CIK),))
        cur.execute("DELETE FROM suppliers WHERE uei IN ('DOCTESTUEI1', 'DOCTESTUEI2')")


def test_document_raw_record_id_points_to_the_record_containing_its_html(
    monkeypatch, db_conn, links_path, two_suppliers_sharing_a_cik
):
    monkeypatch.setattr(run_module, "SECEdgarConnector", _FakeSecEdgarConnector)

    run_module.run(links_path)

    with db_conn.cursor() as cur:
        cur.execute("SELECT raw_record_id FROM documents WHERE cik = %s", (str(TEST_CIK),))
        (raw_record_id,) = cur.fetchone()
    assert raw_record_id is not None

    with db_conn.cursor() as cur:
        cur.execute("SELECT payload->>'html' FROM raw_records WHERE id = %s", (raw_record_id,))
        (html,) = cur.fetchone()
    assert html == "<html>fake 10-K content for test</html>"


def test_rerunning_ingestion_does_not_duplicate_the_document(
    monkeypatch, db_conn, links_path, two_suppliers_sharing_a_cik
):
    monkeypatch.setattr(run_module, "SECEdgarConnector", _FakeSecEdgarConnector)

    run_module.run(links_path)
    run_module.run(links_path)  # identical content -- must not create a second row

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM documents WHERE cik = %s", (str(TEST_CIK),))
        (count,) = cur.fetchone()
    assert count == 1


def test_shared_cik_resolves_the_same_document_for_both_suppliers(
    monkeypatch, db_conn, links_path, two_suppliers_sharing_a_cik
):
    monkeypatch.setattr(run_module, "SECEdgarConnector", _FakeSecEdgarConnector)
    run_module.run(links_path)

    docs_1 = documents_for_supplier(db_conn, two_suppliers_sharing_a_cik["supplier_1"])
    docs_2 = documents_for_supplier(db_conn, two_suppliers_sharing_a_cik["supplier_2"])

    assert len(docs_1) == 1
    assert len(docs_2) == 1
    assert docs_1[0]["document_id"] == docs_2[0]["document_id"]  # same underlying document

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*), count(DISTINCT document_id) FROM documents WHERE cik = %s", (str(TEST_CIK),))
        total, distinct = cur.fetchone()
    assert total == 1  # no duplicate copy was created for the second supplier


def test_document_supplier_id_stays_null_for_shared_cik(
    monkeypatch, db_conn, links_path, two_suppliers_sharing_a_cik
):
    """Never arbitrarily attach a company-wide 10-K to whichever supplier
    happened to be returned first."""
    monkeypatch.setattr(run_module, "SECEdgarConnector", _FakeSecEdgarConnector)
    run_module.run(links_path)

    with db_conn.cursor() as cur:
        cur.execute("SELECT supplier_id FROM documents WHERE cik = %s", (str(TEST_CIK),))
        (supplier_id,) = cur.fetchone()
    assert supplier_id is None
