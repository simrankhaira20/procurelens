"""Integration tests against the live Postgres container for the analytics
views. Uses a small controlled dataset (not the real demo data, which can
change) so the expected numbers are exact and documented."""

import pytest

TEST_NAICS = "99TEST1"
TEST_AGENCY_CODE = "TEST-999"


@pytest.fixture
def two_supplier_slice(db_conn):
    """Two suppliers, one agency, one NAICS code, known obligated values
    (300 and 700 -> shares 30%/70% -> HHI = 30^2 + 70^2 = 5800)."""
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO agencies (name, agency_code) VALUES ('Test Agency', %s) RETURNING agency_id",
            (TEST_AGENCY_CODE,),
        )
        agency_id = cur.fetchone()[0]

        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('Analytics Test Supplier A', 'ANALYTICSUEI_A') "
            "RETURNING supplier_id"
        )
        supplier_a = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('Analytics Test Supplier B', 'ANALYTICSUEI_B') "
            "RETURNING supplier_id"
        )
        supplier_b = cur.fetchone()[0]

        cur.execute(
            """
            INSERT INTO contracts (source_award_id, supplier_id, agency_id, naics_code,
                                    potential_value, obligated_value, award_date)
            VALUES
                ('ANALYTICS-TEST-A', %s, %s, %s, 500, 300, '2024-01-01'),
                ('ANALYTICS-TEST-B', %s, %s, %s, 900, 700, '2024-06-01')
            """,
            (supplier_a, agency_id, TEST_NAICS, supplier_b, agency_id, TEST_NAICS),
        )
    yield {"agency_id": agency_id, "supplier_a": supplier_a, "supplier_b": supplier_b}

    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM contracts WHERE source_award_id LIKE 'ANALYTICS-TEST-%'")
        cur.execute("DELETE FROM suppliers WHERE uei LIKE 'ANALYTICSUEI_%'")
        cur.execute("DELETE FROM agencies WHERE agency_code = %s", (TEST_AGENCY_CODE,))


def test_naics_concentration_hhi_is_correct(db_conn, two_supplier_slice):
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT total_obligated_value, supplier_count, hhi FROM naics_concentration WHERE naics_code = %s",
            (TEST_NAICS,),
        )
        total, supplier_count, hhi = cur.fetchone()
    assert float(total) == 1000.0
    assert supplier_count == 2
    assert float(hhi) == 5800.0  # 30^2 + 70^2


def test_supplier_spend_summary_distinguishes_potential_and_obligated(db_conn, two_supplier_slice):
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT total_potential_value, total_obligated_value FROM supplier_spend_summary WHERE supplier_id = %s",
            (two_supplier_slice["supplier_a"],),
        )
        potential, obligated = cur.fetchone()
    assert float(potential) == 500.0
    assert float(obligated) == 300.0


def test_agency_spend_summary_aggregates_both_suppliers(db_conn, two_supplier_slice):
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT award_count, distinct_suppliers, total_obligated_value FROM agency_spend_summary "
            "WHERE agency_id = %s",
            (two_supplier_slice["agency_id"],),
        )
        award_count, distinct_suppliers, total_obligated = cur.fetchone()
    assert award_count == 2
    assert distinct_suppliers == 2
    assert float(total_obligated) == 1000.0


def test_agency_naics_year_activity_groups_by_year(db_conn, two_supplier_slice):
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT award_year, award_count, total_obligated_value FROM agency_naics_year_activity "
            "WHERE agency_id = %s AND naics_code = %s ORDER BY award_year",
            (two_supplier_slice["agency_id"], TEST_NAICS),
        )
        rows = cur.fetchall()
    # Both test awards have award_date in 2024 -> one grouped row for that year.
    assert rows == [(2024, 2, 1000.0)]


def test_all_four_views_exist(db_conn):
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT table_name FROM information_schema.views WHERE table_schema = 'public'"
        )
        views = {row[0] for row in cur.fetchall()}
    assert {
        "supplier_spend_summary",
        "agency_spend_summary",
        "naics_concentration",
        "agency_naics_year_activity",
    } <= views
