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


def test_award_count_does_not_multiply_with_multiple_contracts_same_supplier(db_conn, two_supplier_slice):
    """Guards against an accidental join fan-out: adding a second contract
    for an EXISTING supplier must add exactly one to award_count, not
    multiply existing counts (which a bad join can cause)."""
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO contracts (source_award_id, supplier_id, agency_id, naics_code, "
            "potential_value, obligated_value, award_date) VALUES "
            "('ANALYTICS-TEST-A2', %s, %s, %s, 50, 50, '2024-02-01')",
            (two_supplier_slice["supplier_a"], two_supplier_slice["agency_id"], TEST_NAICS),
        )
    try:
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT award_count FROM supplier_spend_summary WHERE supplier_id = %s",
                (two_supplier_slice["supplier_a"],),
            )
            (award_count,) = cur.fetchone()
        assert award_count == 2  # not 4, not 1
    finally:
        with db_conn.cursor() as cur:
            cur.execute("DELETE FROM contracts WHERE source_award_id = 'ANALYTICS-TEST-A2'")


# --- PRIORITY 4: fiscal year, not calendar year -------------------------------

@pytest.fixture
def fiscal_year_boundary_slice(db_conn):
    """One supplier/agency, two awards straddling the FY2023/FY2024 boundary:
    Sep 30 is the last day of FY2023; Oct 1 is the first day of FY2024."""
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO agencies (name, agency_code) VALUES ('FY Test Agency', 'TEST-FY1') "
            "RETURNING agency_id"
        )
        agency_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('FY Test Supplier', 'FYTESTUEI1') "
            "RETURNING supplier_id"
        )
        supplier_id = cur.fetchone()[0]
        cur.execute(
            """
            INSERT INTO contracts (source_award_id, supplier_id, agency_id, naics_code,
                                    obligated_value, award_date)
            VALUES
                ('FY-TEST-SEP30', %s, %s, 'FYTESTNAICS', 100, '2023-09-30'),
                ('FY-TEST-OCT01', %s, %s, 'FYTESTNAICS', 200, '2023-10-01')
            """,
            (supplier_id, agency_id, supplier_id, agency_id),
        )
    yield {"agency_id": agency_id, "supplier_id": supplier_id}

    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM contracts WHERE source_award_id LIKE 'FY-TEST-%'")
        cur.execute("DELETE FROM suppliers WHERE uei = 'FYTESTUEI1'")
        cur.execute("DELETE FROM agencies WHERE agency_code = 'TEST-FY1'")


def test_september_30_is_the_prior_fiscal_year(db_conn, fiscal_year_boundary_slice):
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT fiscal_year FROM agency_naics_year_activity WHERE agency_id = %s "
            "AND naics_code = 'FYTESTNAICS' AND total_obligated_value = 100",
            (fiscal_year_boundary_slice["agency_id"],),
        )
        (fiscal_year,) = cur.fetchone()
    assert fiscal_year == 2023


def test_october_1_is_the_next_fiscal_year(db_conn, fiscal_year_boundary_slice):
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT fiscal_year FROM agency_naics_year_activity WHERE agency_id = %s "
            "AND naics_code = 'FYTESTNAICS' AND total_obligated_value = 200",
            (fiscal_year_boundary_slice["agency_id"],),
        )
        (fiscal_year,) = cur.fetchone()
    assert fiscal_year == 2024


# --- PRIORITY 7: HHI with negative obligation adjustments ---------------------

def test_supplier_with_net_negative_obligation_is_excluded_from_hhi(db_conn):
    """A supplier whose net obligated total within a NAICS is negative (large
    de-obligation) has no meaningful market "share" and must be excluded from
    both the numerator and the denominator -- not zeroed, not made positive."""
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO agencies (name, agency_code) VALUES ('Neg Test Agency', 'TEST-NEG1') "
            "RETURNING agency_id"
        )
        agency_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('Positive Supplier', 'NEGTESTUEI_POS') "
            "RETURNING supplier_id"
        )
        supplier_pos = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('Net Negative Supplier', 'NEGTESTUEI_NEG') "
            "RETURNING supplier_id"
        )
        supplier_neg = cur.fetchone()[0]
        cur.execute(
            """
            INSERT INTO contracts (source_award_id, supplier_id, agency_id, naics_code, obligated_value, award_date)
            VALUES
                ('NEG-TEST-POS', %s, %s, '99TEST2', 1000, '2024-01-01'),
                ('NEG-TEST-NEG', %s, %s, '99TEST2', -500, '2024-01-01')
            """,
            (supplier_pos, agency_id, supplier_neg, agency_id),
        )
    try:
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT total_obligated_value, supplier_count, hhi FROM naics_concentration WHERE naics_code = '99TEST2'"
            )
            total, supplier_count, hhi = cur.fetchone()
        # Only the positive supplier counts -- not "1000 + (-500) = 500 total,
        # 2 suppliers". The negative supplier contributes to neither.
        assert float(total) == 1000.0
        assert supplier_count == 1
        assert float(hhi) == 10000.0  # the one remaining supplier has 100% share
    finally:
        with db_conn.cursor() as cur:
            cur.execute("DELETE FROM contracts WHERE source_award_id LIKE 'NEG-TEST-%'")
            cur.execute("DELETE FROM suppliers WHERE uei IN ('NEGTESTUEI_POS', 'NEGTESTUEI_NEG')")
            cur.execute("DELETE FROM agencies WHERE agency_code = 'TEST-NEG1'")


def test_naics_with_all_suppliers_net_negative_produces_no_row(db_conn):
    """If every supplier in a category nets to <= 0, there is no positive
    total to divide shares of -- the category must not appear in the view
    at all, rather than emitting a misleading or divide-by-zero HHI."""
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO agencies (name, agency_code) VALUES ('AllNeg Test Agency', 'TEST-NEG2') "
            "RETURNING agency_id"
        )
        agency_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO suppliers (canonical_name, uei) VALUES ('All Negative Supplier', 'NEGTESTUEI_ALL') "
            "RETURNING supplier_id"
        )
        supplier_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO contracts (source_award_id, supplier_id, agency_id, naics_code, obligated_value, award_date) "
            "VALUES ('NEG-TEST-ALL', %s, %s, '99TEST3', -200, '2024-01-01')",
            (supplier_id, agency_id),
        )
    try:
        with db_conn.cursor() as cur:
            cur.execute("SELECT * FROM naics_concentration WHERE naics_code = '99TEST3'")
            rows = cur.fetchall()
        assert rows == []
    finally:
        with db_conn.cursor() as cur:
            cur.execute("DELETE FROM contracts WHERE source_award_id = 'NEG-TEST-ALL'")
            cur.execute("DELETE FROM suppliers WHERE uei = 'NEGTESTUEI_ALL'")
            cur.execute("DELETE FROM agencies WHERE agency_code = 'TEST-NEG2'")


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
