"""Tests for pipeline/fact_extraction.py.

parse_and_validate() tests are pure unit tests (fixture strings, no DB, no
network). The pipeline-level tests use a FAKE provider (no real LLM call,
same pattern as Day 2/3's FakeConnector) against the live Postgres
container to prove the DB-side orchestration -- fact_class split,
idempotent rerun, continuation after a failure -- for real.
"""

import uuid

import pytest
from psycopg.types.json import Json

from pipeline import fact_extraction
from pipeline.fact_extraction import ExtractionParseError, parse_and_validate
from service.llm_provider import LLMResponse

SOURCE = "test_fact_extraction_source"
TEST_CIK = "900901"


# --- parse_and_validate: pure unit tests --------------------------------------

def test_parses_valid_json():
    text = '{"named_risk_factors": ["cybersecurity risk", "supply chain risk"], "risk_summary": "The company faces operational risks."}'
    result = parse_and_validate(text)
    assert result["named_risk_factors"] == ["cybersecurity risk", "supply chain risk"]
    assert result["risk_summary"] == "The company faces operational risks."


def test_strips_markdown_code_fence():
    text = '```json\n{"named_risk_factors": ["risk a"], "risk_summary": "Summary text."}\n```'
    result = parse_and_validate(text)
    assert result["named_risk_factors"] == ["risk a"]


def test_malformed_json_raises():
    with pytest.raises(ExtractionParseError):
        parse_and_validate("this is not json at all")


def test_json_array_instead_of_object_raises():
    with pytest.raises(ExtractionParseError):
        parse_and_validate('["not", "an", "object"]')


def test_missing_named_risk_factors_raises():
    with pytest.raises(ExtractionParseError):
        parse_and_validate('{"risk_summary": "Summary only."}')


def test_empty_named_risk_factors_list_is_a_legitimate_outcome_not_a_failure():
    """Confirmed live against the real model (qwen3:8b via Ollama): a chunk
    that turns out to be SEC filer-classification/internal-controls
    boilerplate, not narrative risk text, legitimately produces
    named_risk_factors=[] -- the model correctly following "do not invent
    risks not mentioned", not a parsing failure."""
    result = parse_and_validate('{"named_risk_factors": [], "risk_summary": "No specific risks named in this excerpt."}')
    assert result["named_risk_factors"] == []
    assert result["risk_summary"] == "No specific risks named in this excerpt."


def test_missing_risk_summary_raises():
    with pytest.raises(ExtractionParseError):
        parse_and_validate('{"named_risk_factors": ["risk a"]}')


def test_empty_risk_summary_raises():
    with pytest.raises(ExtractionParseError):
        parse_and_validate('{"named_risk_factors": ["risk a"], "risk_summary": ""}')


def test_non_string_risk_factor_items_are_filtered_out():
    text = '{"named_risk_factors": ["real risk", 123, null, "another risk"], "risk_summary": "Summary."}'
    result = parse_and_validate(text)
    assert result["named_risk_factors"] == ["real risk", "another risk"]


def test_all_non_string_risk_factors_raises():
    with pytest.raises(ExtractionParseError):
        parse_and_validate('{"named_risk_factors": [123, null], "risk_summary": "Summary."}')


def test_excess_risk_factors_are_truncated_to_max():
    factors = [f"risk {i}" for i in range(20)]
    text = f'{{"named_risk_factors": {factors!r}, "risk_summary": "Summary."}}'.replace("'", '"')
    result = parse_and_validate(text)
    assert len(result["named_risk_factors"]) == fact_extraction.MAX_RISK_FACTORS


def test_oversized_summary_is_truncated():
    long_summary = "x" * 5000
    text = f'{{"named_risk_factors": ["risk a"], "risk_summary": "{long_summary}"}}'
    result = parse_and_validate(text)
    assert len(result["risk_summary"]) == fact_extraction.MAX_SUMMARY_CHARS


# --- pipeline-level integration tests (live DB, fake provider) ---------------

class _FakeProvider:
    def __init__(self, response_text):
        self._response_text = response_text
        self.calls = []

    def generate(self, messages, tools=None):
        self.calls.append(messages)
        return LLMResponse(text=self._response_text)


class _ExplodingProvider:
    def generate(self, messages, tools=None):
        return LLMResponse(text="not valid json")


def _insert_document_with_chunks(conn, chunks: list) -> str:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO documents (cik, document_type, source_url, sha256) VALUES "
            "(%s, '10-K', 'https://example.test/fact-extraction.htm', %s) RETURNING document_id",
            (TEST_CIK, f"FACTTEST-SHA-{uuid.uuid4()}"),
        )
        document_id = cur.fetchone()[0]
        for i, (section_label, text) in enumerate(chunks):
            cur.execute(
                "INSERT INTO document_chunks (document_id, section_label, chunk_index, chunk_text) "
                "VALUES (%s, %s, %s, %s)",
                (document_id, section_label, i, text),
            )
    return document_id


@pytest.fixture
def cleanup(db_conn):
    yield
    with db_conn.cursor() as cur:
        cur.execute(
            "DELETE FROM extracted_facts WHERE document_id IN (SELECT document_id FROM documents WHERE cik = %s)",
            (TEST_CIK,),
        )
        cur.execute(
            "DELETE FROM document_chunks WHERE document_id IN (SELECT document_id FROM documents WHERE cik = %s)",
            (TEST_CIK,),
        )
        cur.execute("DELETE FROM documents WHERE cik = %s", (TEST_CIK,))


def test_pick_source_chunk_prefers_risk_labeled_section(db_conn, cleanup):
    document_id = _insert_document_with_chunks(
        db_conn,
        [
            ("Item 1. Business", "A very long business description. " * 50),
            ("Item 1A. Risk Factors", "Short risk text."),
        ],
    )
    chunk = fact_extraction.pick_source_chunk(db_conn, document_id)
    assert chunk["section_label"] == "Item 1A. Risk Factors"


def test_pick_source_chunk_falls_back_to_longest_when_no_risk_section(db_conn, cleanup):
    document_id = _insert_document_with_chunks(
        db_conn,
        [
            ("Item 1. Business", "Short."),
            ("Item 7. MD&A", "A much longer section of narrative text here. " * 20),
        ],
    )
    chunk = fact_extraction.pick_source_chunk(db_conn, document_id)
    assert chunk["section_label"] == "Item 7. MD&A"


def test_extract_facts_writes_correct_fact_class_split(db_conn, cleanup):
    document_id = _insert_document_with_chunks(
        db_conn, [("Item 1A. Risk Factors", "We face cybersecurity and supply chain risks.")]
    )
    provider = _FakeProvider(
        '{"named_risk_factors": ["cybersecurity risk", "supply chain risk"], '
        '"risk_summary": "The company faces operational and security risks."}'
    )

    result = fact_extraction.extract_facts_for_document(db_conn, provider, document_id)

    assert result["status"] == "processed"
    assert result["facts"] == 3  # 2 risk factors + 1 summary

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT fact_class, fact_type, fact_value FROM extracted_facts WHERE document_id = %s ORDER BY fact_type",
            (document_id,),
        )
        rows = cur.fetchall()

    risk_rows = [r for r in rows if r[1] == "named_risk_factor"]
    summary_rows = [r for r in rows if r[1] == "risk_summary"]
    assert len(risk_rows) == 2
    assert all(r[0] == "extracted_fact" for r in risk_rows)
    assert len(summary_rows) == 1
    assert summary_rows[0][0] == "model_interpretation"


def test_extract_facts_handles_zero_risk_factors_as_processed_not_failed(db_conn, cleanup):
    """End-to-end version of the real finding: a valid response with an
    empty named_risk_factors list must produce status='processed' with
    just the summary fact, never status/error-as-failed."""
    document_id = _insert_document_with_chunks(
        db_conn, [("Item 1A. Risk Factors", "Boilerplate SEC filer classification disclosure text.")]
    )
    provider = _FakeProvider(
        '{"named_risk_factors": [], "risk_summary": "No specific risks named in this excerpt."}'
    )

    result = fact_extraction.extract_facts_for_document(db_conn, provider, document_id)

    assert result["status"] == "processed"
    assert result["facts"] == 1  # summary only, zero risk-factor rows

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT fact_class, fact_type FROM extracted_facts WHERE document_id = %s", (document_id,)
        )
        rows = cur.fetchall()
    assert rows == [("model_interpretation", "risk_summary")]


def test_document_with_no_chunks_is_empty_not_failed(db_conn, cleanup):
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO documents (cik, document_type, source_url, sha256) VALUES "
            "(%s, '10-K', 'https://example.test/empty.htm', 'FACTTEST-EMPTY-SHA') RETURNING document_id",
            (TEST_CIK,),
        )
        document_id = cur.fetchone()[0]

    result = fact_extraction.extract_facts_for_document(db_conn, _FakeProvider("{}"), document_id)
    assert result["status"] == "empty"
    assert result["facts"] == 0


def test_rerun_replaces_facts_not_duplicates(db_conn, cleanup):
    document_id = _insert_document_with_chunks(
        db_conn, [("Item 1A. Risk Factors", "We face cybersecurity risk.")]
    )
    provider = _FakeProvider('{"named_risk_factors": ["cybersecurity risk"], "risk_summary": "Summary one."}')
    fact_extraction.extract_facts_for_document(db_conn, provider, document_id)
    fact_extraction.extract_facts_for_document(db_conn, provider, document_id)  # rerun, identical content

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM extracted_facts WHERE document_id = %s", (document_id,))
        (count,) = cur.fetchone()
    assert count == 2  # not 4


def test_run_counts_parse_failure_and_continues_to_next_document(db_conn, cleanup):
    bad_doc = _insert_document_with_chunks(db_conn, [("Item 1A. Risk Factors", "Bad doc text.")])
    good_doc = _insert_document_with_chunks(db_conn, [("Item 1A. Risk Factors", "Good doc text.")])

    def fake_get_provider():
        class SwitchingProvider:
            def generate(self, messages, tools=None):
                content = messages[0]["content"]
                if "Bad doc text" in content:
                    return LLMResponse(text="not json")
                return LLMResponse(
                    text='{"named_risk_factors": ["some risk"], "risk_summary": "Fine summary."}'
                )
        return SwitchingProvider()

    import pipeline.fact_extraction as fe_module
    original_get_provider = fe_module.get_provider
    fe_module.get_provider = fake_get_provider
    try:
        # Scoped to exactly these two documents -- run() with no argument
        # would scan the whole table, including the real demo corpus.
        result = fe_module.run(document_ids=[bad_doc, good_doc])
    finally:
        fe_module.get_provider = original_get_provider

    failed_ids = {f["document_id"] for f in result["failures"]}
    assert str(bad_doc) in failed_ids
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM extracted_facts WHERE document_id = %s", (good_doc,))
        (good_count,) = cur.fetchone()
        cur.execute("SELECT count(*) FROM extracted_facts WHERE document_id = %s", (bad_doc,))
        (bad_count,) = cur.fetchone()
    assert good_count > 0  # the good document still got processed
    assert bad_count == 0  # the bad one never wrote partial facts
