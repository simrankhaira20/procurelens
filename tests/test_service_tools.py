"""Integration tests against the live Postgres container for service/queries.py
and service/tools.py. Uses the real demo data (USAspending/SEC corpus from
Days 2-4) for realistic checks, plus a small controlled fixture for exact
ranking/ambiguity assertions."""

import pytest

from service import queries
from service.tools import MAX_RESULT_LIMIT, TOOL_SCHEMAS, ToolArgumentError, call_tool


# --- TOOL_SCHEMAS structure ----------------------------------------------------

def test_tool_schemas_have_required_shape():
    assert len(TOOL_SCHEMAS) == 5
    names = {t["name"] for t in TOOL_SCHEMAS}
    assert names == {
        "get_supplier_profile", "get_contract_spend", "get_top_suppliers",
        "get_supplier_concentration", "search_supplier_documents",
    }
    for tool in TOOL_SCHEMAS:
        assert isinstance(tool["description"], str) and tool["description"]
        schema = tool["input_schema"]
        assert schema["type"] == "object"
        assert "properties" in schema
        assert "required" in schema
        for req in schema["required"]:
            assert req in schema["properties"]


def test_call_tool_raises_keyerror_for_unknown_tool(db_conn):
    with pytest.raises(KeyError):
        call_tool(db_conn, "not_a_real_tool", {})


# --- get_supplier_profile, against real demo data -----------------------------

def test_get_supplier_profile_finds_real_supplier(db_conn):
    # "LEIDOS" alone is ambiguous in the real data (multiple UEIs share that
    # name -- by design, see Day 3). ACCENTURE FEDERAL SERVICES LLC is the
    # one genuinely unique canonical_name among the linked suppliers.
    result = queries.get_supplier_profile(db_conn, "ACCENTURE FEDERAL")
    assert result["found"] is True
    assert "ACCENTURE FEDERAL" in result["canonical_name"]
    assert result["cik_links"]  # linked to Accenture plc's CIK in config/sec_links.yaml
    assert result["award_count"] > 0
    assert result["total_obligated_value"] > 0


def test_get_supplier_profile_real_multi_uei_name_is_ambiguous_not_arbitrary(db_conn):
    """LEIDOS genuinely has multiple distinct UEIs sharing the name
    'LEIDOS, INC.' in the real ingested data (Day 3's never-silently-merge
    design) -- the tool must say "ambiguous", never silently pick one."""
    result = queries.get_supplier_profile(db_conn, "LEIDOS")
    assert result["found"] is False
    assert len(result["candidates"]) > 1


def test_get_supplier_profile_not_found(db_conn):
    result = queries.get_supplier_profile(db_conn, "DEFINITELY NOT A REAL SUPPLIER NAME XYZ")
    assert result["found"] is False
    assert "No supplier found" in result["message"]


def test_get_supplier_profile_ambiguous_returns_candidates(db_conn):
    # "CORPORATION" matches many real suppliers in the demo data.
    result = queries.get_supplier_profile(db_conn, "CORPORATION")
    assert result["found"] is False
    assert "candidates" in result
    assert len(result["candidates"]) > 1


def test_call_tool_dispatches_get_supplier_profile(db_conn):
    result = call_tool(db_conn, "get_supplier_profile", {"supplier_name": "ACCENTURE FEDERAL"})
    assert result["found"] is True


# --- get_contract_spend, against real demo data --------------------------------

def test_get_contract_spend_unfiltered_matches_known_total(db_conn):
    # 500 real contracts ingested across Days 2-3.
    result = queries.get_contract_spend(db_conn)
    assert result["award_count"] == 500
    assert result["total_obligated_value"] > 0


def test_get_contract_spend_filtered_by_naics_is_subset_of_total(db_conn):
    total = queries.get_contract_spend(db_conn)
    filtered = queries.get_contract_spend(db_conn, naics_code="541512")
    assert 0 < filtered["award_count"] < total["award_count"]


def test_get_contract_spend_filtered_by_agency(db_conn):
    result = queries.get_contract_spend(db_conn, agency_name="Department of Defense")
    assert result["award_count"] > 0
    assert result["filters"]["agency_name"] == "Department of Defense"


def test_get_contract_spend_no_matches_returns_zero_not_error(db_conn):
    result = queries.get_contract_spend(db_conn, naics_code="000000")
    assert result["award_count"] == 0
    assert result["total_obligated_value"] == 0.0


# --- get_top_suppliers ----------------------------------------------------------

def test_get_top_suppliers_returns_ranked_descending(db_conn):
    result = queries.get_top_suppliers(db_conn, top_n=5)
    values = [s["total_obligated_value"] for s in result["suppliers"]]
    assert values == sorted(values, reverse=True)
    assert len(result["suppliers"]) == 5


def test_get_top_suppliers_respects_naics_filter(db_conn):
    result = queries.get_top_suppliers(db_conn, naics_code="541512", top_n=3)
    assert len(result["suppliers"]) <= 3
    assert result["filters"]["naics_code"] == "541512"


# --- get_supplier_concentration --------------------------------------------------

def test_get_supplier_concentration_known_naics(db_conn):
    result = queries.get_supplier_concentration(db_conn, "541512")
    assert result["found"] is True
    assert 0 <= result["hhi"] <= 10000
    assert result["concentration_band"] in {"unconcentrated", "moderately concentrated", "highly concentrated"}


def test_get_supplier_concentration_unknown_naics(db_conn):
    result = queries.get_supplier_concentration(db_conn, "999999")
    assert result["found"] is False
    assert "message" in result


def test_concentration_band_matches_hhi_thresholds(db_conn):
    result = queries.get_supplier_concentration(db_conn, "541512")
    hhi = result["hhi"]
    band = result["concentration_band"]
    if hhi > 2500:
        assert band == "highly concentrated"
    elif hhi > 1500:
        assert band == "moderately concentrated"
    else:
        assert band == "unconcentrated"


# --- search_supplier_documents ---------------------------------------------------

def test_search_supplier_documents_unscoped_returns_results(db_conn):
    result = queries.search_supplier_documents(db_conn, "cybersecurity risk factors", top_k=3)
    assert len(result["results"]) > 0
    for r in result["results"]:
        for field in ["chunk_id", "document_id", "cik", "source_url", "section_label", "chunk_text", "similarity"]:
            assert field in r


def test_search_supplier_documents_scoped_to_real_supplier(db_conn):
    result = queries.search_supplier_documents(db_conn, "business risks", supplier_name="ACCENTURE FEDERAL", top_k=3)
    assert "results" in result
    assert all(r["cik"] for r in result["results"])


def test_search_supplier_documents_unknown_supplier_returns_not_found(db_conn):
    result = queries.search_supplier_documents(db_conn, "anything", supplier_name="NOT A REAL SUPPLIER XYZ")
    assert result.get("found") is False


def test_call_tool_dispatches_search_supplier_documents(db_conn):
    result = call_tool(db_conn, "search_supplier_documents", {"query": "cybersecurity risk", "top_k": 2})
    assert len(result["results"]) <= 2


# --- PART B.4: dataset-scope disclosure in tool results, not only the README ---

def test_get_supplier_profile_includes_dataset_scope(db_conn):
    result = queries.get_supplier_profile(db_conn, "ACCENTURE FEDERAL")
    assert "bounded ingested sample" in result["dataset_scope"]


def test_get_contract_spend_includes_dataset_scope(db_conn):
    result = queries.get_contract_spend(db_conn)
    assert "bounded ingested sample" in result["dataset_scope"]


def test_get_contract_spend_with_fiscal_year_includes_date_semantics_caveat(db_conn):
    result = queries.get_contract_spend(db_conn, fiscal_year=2024)
    assert "date_semantics_caveat" in result
    assert "award_date" in result["date_semantics_caveat"]


def test_get_contract_spend_without_fiscal_year_omits_date_caveat(db_conn):
    result = queries.get_contract_spend(db_conn)
    assert "date_semantics_caveat" not in result


def test_get_top_suppliers_includes_dataset_scope_and_ranking_caveat(db_conn):
    result = queries.get_top_suppliers(db_conn, top_n=3)
    assert "bounded ingested sample" in result["dataset_scope"]
    assert "ranking_caveat" in result


def test_get_supplier_concentration_includes_dataset_scope(db_conn):
    result = queries.get_supplier_concentration(db_conn, "541512")
    assert "bounded ingested sample" in result["dataset_scope"]
    assert "concentration_caveat" in result


def test_get_supplier_concentration_not_found_still_includes_dataset_scope(db_conn):
    result = queries.get_supplier_concentration(db_conn, "999999")
    assert "dataset_scope" in result


def test_potential_and_obligated_value_remain_separate_measures(db_conn):
    """PART B.4 explicitly requires this is preserved, not collapsed while
    adding the scope disclosure."""
    result = queries.get_supplier_profile(db_conn, "ACCENTURE FEDERAL")
    assert "total_potential_value" in result
    assert "total_obligated_value" in result
    assert result["total_potential_value"] != result["total_obligated_value"]


# --- PART B.5: fact provenance -- chunk_id traceability, section + excerpt join ---

def test_get_extracted_facts_for_document_joins_section_and_excerpt(db_conn):
    """Exercises the real demo corpus end to end: insert one fact against
    a real chunk, confirm the join surfaces its section_label/chunk_text/
    source_url -- what Day 6's dashboard needs to show evidence alongside
    a fact."""
    with db_conn.cursor() as cur:
        cur.execute("SELECT document_id, chunk_id, section_label FROM document_chunks LIMIT 1")
        document_id, chunk_id, section_label = cur.fetchone()
        cur.execute(
            "INSERT INTO extracted_facts (document_id, chunk_id, fact_class, fact_type, fact_value) "
            "VALUES (%s, %s, 'extracted_fact', 'named_risk_factor', 'test provenance risk') RETURNING fact_id",
            (document_id, chunk_id),
        )
        fact_id = cur.fetchone()[0]
    try:
        facts = queries.get_extracted_facts_for_document(db_conn, document_id)
        match = next(f for f in facts if f["fact_id"] == fact_id)
        assert match["chunk_id"] == chunk_id
        assert match["section_label"] == section_label
        assert match["chunk_text"]  # the actual excerpt is present
        assert match["source_url"]
        assert match["validation_status"] == "pending"  # never auto-validated
    finally:
        with db_conn.cursor() as cur:
            cur.execute("DELETE FROM extracted_facts WHERE fact_id = %s", (fact_id,))


# --- PART B.6: tool argument validation -- blank/missing/wrong-type/out-of-range ---

def test_call_tool_rejects_missing_required_string(db_conn):
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "get_supplier_profile", {})


def test_call_tool_rejects_blank_required_string(db_conn):
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "get_supplier_profile", {"supplier_name": "   "})


def test_call_tool_rejects_wrong_type_for_required_string(db_conn):
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "get_supplier_concentration", {"naics_code": 541512})  # int, not str


def test_call_tool_rejects_blank_optional_string(db_conn):
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "get_contract_spend", {"agency_name": ""})


def test_call_tool_rejects_wrong_type_for_optional_int(db_conn):
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "get_top_suppliers", {"top_n": "five"})


def test_call_tool_rejects_negative_top_n(db_conn):
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "get_top_suppliers", {"top_n": -1})


def test_call_tool_rejects_zero_top_n(db_conn):
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "get_top_suppliers", {"top_n": 0})


def test_call_tool_rejects_excessive_top_n(db_conn):
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "get_top_suppliers", {"top_n": MAX_RESULT_LIMIT + 1})


def test_call_tool_accepts_top_n_at_the_max_boundary(db_conn):
    result = call_tool(db_conn, "get_top_suppliers", {"top_n": MAX_RESULT_LIMIT})
    assert len(result["suppliers"]) <= MAX_RESULT_LIMIT


def test_call_tool_rejects_bool_as_int_for_top_k(db_conn):
    """bool is technically an int subclass in Python -- must not sneak
    through an isinstance(value, int) check."""
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "search_supplier_documents", {"query": "risk", "top_k": True})


def test_call_tool_rejects_fiscal_year_out_of_range(db_conn):
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "get_contract_spend", {"fiscal_year": 1500})


def test_call_tool_rejects_non_object_arguments(db_conn):
    with pytest.raises(ToolArgumentError):
        call_tool(db_conn, "get_supplier_profile", "LEIDOS")  # string, not a dict


def test_call_tool_still_raises_keyerror_for_unknown_tool_after_validation_added(db_conn):
    with pytest.raises(KeyError):
        call_tool(db_conn, "not_a_real_tool", {"anything": "goes"})


def test_call_tool_does_not_interpolate_arguments_into_sql(db_conn):
    """A classic injection probe: this must either return zero matches or
    raise validation/DB errors -- it must never execute as SQL."""
    result = call_tool(db_conn, "get_supplier_profile", {"supplier_name": "'; DROP TABLE suppliers; --"})
    assert result["found"] is False
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM suppliers")
        (count,) = cur.fetchone()
    assert count > 0  # the table is still there


# --- Day 6 dashboard plumbing: not LLM tools, just reused query functions ---

def test_get_dataset_summary_matches_known_real_counts(db_conn):
    result = queries.get_dataset_summary(db_conn)
    assert result["contract_count"] == 500
    assert result["agency_count"] == 5
    assert result["supplier_count"] > 0
    assert result["document_count"] == 11
    assert "dataset_scope" in result


def test_get_supplier_contracts_returns_rows_for_a_real_supplier(db_conn):
    profile = queries.get_supplier_profile(db_conn, "ACCENTURE FEDERAL")
    assert profile["found"] is True
    contracts = queries.get_supplier_contracts(db_conn, profile["supplier_id"])
    assert len(contracts) == profile["award_count"]
    for c in contracts:
        assert "potential_value" in c and "obligated_value" in c
        assert "agency_name" in c


def test_get_supplier_contracts_empty_for_unknown_supplier(db_conn):
    import uuid

    contracts = queries.get_supplier_contracts(db_conn, str(uuid.uuid4()))
    assert contracts == []


def test_get_fiscal_year_activity_returns_sane_rows(db_conn):
    result = queries.get_fiscal_year_activity(db_conn)
    assert "rows" in result
    assert "dataset_scope" in result
    assert "date_semantics_caveat" in result
    for row in result["rows"]:
        assert "fiscal_year" in row and "award_count" in row and "total_obligated_value" in row


def test_get_fiscal_year_activity_min_fiscal_year_filters_out_earlier_rows(db_conn):
    result = queries.get_fiscal_year_activity(db_conn, min_fiscal_year=2023)
    assert all(row["fiscal_year"] >= 2023 for row in result["rows"])


def test_get_fiscal_year_activity_respects_naics_filter(db_conn):
    result_all = queries.get_fiscal_year_activity(db_conn)
    result_naics = queries.get_fiscal_year_activity(db_conn, naics_code="541512")
    total_all = sum(r["award_count"] for r in result_all["rows"])
    total_naics = sum(r["award_count"] for r in result_naics["rows"])
    assert 0 < total_naics < total_all


# --- Consolidated Days 6-9 pass, item 1: fiscal-year chart must be honest
# about grouping by original award_date (date_signed), not actual activity ---

def test_get_fiscal_year_activity_title_and_caveat_disclose_original_signing_date(db_conn):
    result = queries.get_fiscal_year_activity(db_conn)
    assert result["chart_title"] == queries.ORIGINAL_AWARD_DATE_CHART_TITLE
    assert "Original Award-Date" in result["chart_title"]
    assert "activity" not in result["chart_title"].lower()
    caveat = result["date_semantics_caveat"]
    assert "original" in caveat.lower() and "award_date" in caveat
    assert "NOT a measure of actual procurement activity" in caveat


def test_get_fiscal_year_activity_rows_actually_match_a_direct_award_date_groupby(db_conn):
    """Proves the chart's grouping really is award_date (date_signed), not
    some other date -- cross-checks against a direct query on contracts
    using the same US federal fiscal-year math as db/schema.sql, rather
    than trusting the view's own name."""
    result = queries.get_fiscal_year_activity(db_conn, naics_code="541512")
    with db_conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                (CASE WHEN extract(MONTH FROM award_date) >= 10
                      THEN extract(YEAR FROM award_date) + 1
                      ELSE extract(YEAR FROM award_date) END) AS fiscal_year,
                count(*), coalesce(sum(obligated_value), 0)
            FROM contracts
            WHERE naics_code = '541512'
            GROUP BY fiscal_year
            ORDER BY fiscal_year
            """
        )
        direct_rows = {int(r[0]): (r[1], float(r[2])) for r in cur.fetchall()}

    for row in result["rows"]:
        expected_count, expected_obligated = direct_rows[row["fiscal_year"]]
        assert row["award_count"] == expected_count
        assert row["total_obligated_value"] == pytest.approx(expected_obligated)


# --- Day 7 dashboard plumbing ---

def test_list_documents_returns_all_11_real_documents(db_conn):
    docs = queries.list_documents(db_conn)
    assert len(docs) == 11
    for d in docs:
        assert d["document_type"] == "10-K"
        assert d["cik"]
        assert d["supplier_names"]  # either a real name or the "(no linked supplier)" placeholder


def test_list_documents_shows_shared_cik_suppliers_together(db_conn):
    docs = queries.list_documents(db_conn)
    multi_supplier_docs = [d for d in docs if ", " in d["supplier_names"]]
    assert len(multi_supplier_docs) >= 1  # the GD/Electric Boat shared-CIK case
