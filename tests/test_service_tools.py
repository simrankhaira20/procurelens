"""Integration tests against the live Postgres container for service/queries.py
and service/tools.py. Uses the real demo data (USAspending/SEC corpus from
Days 2-4) for realistic checks, plus a small controlled fixture for exact
ranking/ambiguity assertions."""

import pytest

from service import queries
from service.tools import TOOL_SCHEMAS, call_tool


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
