"""Extracts a small, fixed set of structured facts per document via the
configured LLMProvider (Ollama by default, zero-cost; Claude only if
MODEL_PROVIDER=anthropic) -- not an elaborate general-purpose extraction
framework. Deliberately two fact types:

  - named_risk_factor (fact_class='extracted_fact'): short risk-factor
    names the model found literally stated/headed in the source excerpt.
  - risk_summary (fact_class='model_interpretation'): a one/two-sentence
    synthesis in the model's own words.

That distinction is the whole point: a model's synthesis can never
silently pass as a verified fact, per the schema's own fact_class design.
Note what fact_class does NOT mean, though: 'extracted_fact' means the
model found that risk factor named in the one excerpt it was shown. It is
not independently verified, and it is not a claim about the rest of the
document -- see the LIMITATION below.

Source excerpt selection is plain SQL (prefers a chunk whose section_label
mentions "risk", falls back to the document's longest chunk) -- not an
embedding search, since we already know which document we're extracting
from.

LIMITATION (by design, not an oversight): every fact here is grounded in
ONE selected excerpt per document, not a full-document risk assessment.
A company's 10-K may describe risks in several sections this never reads.
Every fact keeps its exact source chunk_id (extracted_facts.chunk_id), so
it is always traceable to document -> section_label -> the precise
excerpt that produced it (service.queries.get_extracted_facts_for_document
joins this for display) -- but "traceable to an excerpt" is a narrower
claim than "a comprehensive analysis of the filing", and nothing here
should be presented as the latter.
"""

import json
import logging
import re
from typing import List, Optional

import psycopg

from config.logging import configure_logging
from config.settings import settings
from service.llm_provider import get_provider

logger = logging.getLogger(__name__)

MAX_EXCERPT_CHARS = 3000
MAX_RISK_FACTORS = 6
MAX_SUMMARY_CHARS = 600

EXTRACTION_PROMPT = """You are analyzing an excerpt from a company's SEC 10-K filing.

Read the excerpt below and respond with ONLY a JSON object (no other text, no markdown \
fences) in exactly this shape:

{{"named_risk_factors": ["...", "..."], "risk_summary": "..."}}

Rules:
- "named_risk_factors": 2 to 4 short risk-factor names that are explicitly named or headed \
in the excerpt (e.g. "cybersecurity risk", "government shutdown risk"). Use the excerpt's \
own wording. Do not invent risks that are not mentioned in the excerpt.
- "risk_summary": one or two sentences, in your own words, summarizing the company's overall \
risk profile based on this excerpt only.

Excerpt:
\"\"\"
{chunk_text}
\"\"\"
"""


class ExtractionParseError(Exception):
    """The model's response could not be parsed/validated as the expected
    JSON shape -- counted as a failure, not silently ignored."""


def fetch_pending_documents(conn) -> List[str]:
    """Documents with chunks but no facts yet -- the idempotency boundary,
    same pattern as pipeline/documents.py's fetch_pending_documents."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT d.document_id
            FROM documents d
            JOIN document_chunks dc ON dc.document_id = d.document_id
            WHERE NOT EXISTS (SELECT 1 FROM extracted_facts ef WHERE ef.document_id = d.document_id)
            """
        )
        return [row[0] for row in cur.fetchall()]


def pick_source_chunk(conn, document_id) -> Optional[dict]:
    """Prefers a risk-labeled chunk; falls back to the document's longest
    chunk if no section_label mentions "risk" (deterministic, no embedding
    search needed -- we already know the document). Picks exactly ONE
    chunk per document -- this is the module's acceptable MVP shortcut
    (see module docstring LIMITATION), not a full-document scan."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT chunk_id, chunk_text, section_label
            FROM document_chunks
            WHERE document_id = %s
            ORDER BY (section_label ILIKE %s) DESC, length(chunk_text) DESC
            LIMIT 1
            """,
            (document_id, "%risk%"),
        )
        row = cur.fetchone()
    if row is None:
        return None
    return {"chunk_id": row[0], "chunk_text": row[1], "section_label": row[2]}


def _strip_markdown_fence(text: str) -> str:
    text = text.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    return match.group(1) if match else text


def parse_and_validate(response_text: str) -> dict:
    """Raises ExtractionParseError for anything that isn't the expected
    shape -- a model that returns prose, malformed JSON, or the wrong
    field types must fail loudly, not insert garbage facts."""
    cleaned = _strip_markdown_fence(response_text)
    try:
        parsed = json.loads(cleaned)
    except (json.JSONDecodeError, TypeError) as exc:
        raise ExtractionParseError(f"response was not valid JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ExtractionParseError("response JSON was not an object")

    risk_factors = parsed.get("named_risk_factors")
    if not isinstance(risk_factors, list):
        raise ExtractionParseError("'named_risk_factors' missing or not a list")
    clean_factors = []
    for item in risk_factors[:MAX_RISK_FACTORS]:
        if isinstance(item, str) and item.strip():
            clean_factors.append(item.strip()[:200])
    # An empty list is a legitimate outcome: confirmed live against the real
    # model (qwen3:8b via Ollama) returning named_risk_factors=[] for an
    # excerpt that genuinely had no narrative risk content -- SEC
    # filer-classification/internal-controls boilerplate, not "Item 1A"
    # prose -- exactly the instructed behavior ("do not invent risks not
    # mentioned"). Only a NON-EMPTY list that contained nothing usable
    # (garbage types, not an honest "found none") is a real parse failure.
    if risk_factors and not clean_factors:
        raise ExtractionParseError("'named_risk_factors' contained no usable strings")

    summary = parsed.get("risk_summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ExtractionParseError("'risk_summary' missing or not a non-empty string")

    return {"named_risk_factors": clean_factors, "risk_summary": summary.strip()[:MAX_SUMMARY_CHARS]}


def store_facts(conn, document_id, chunk_id, validated: dict) -> int:
    """Delete-then-insert per document, inside one transaction -- same
    rerun-safety pattern as pipeline/documents.py's store_chunks. No
    confidence score is stored: neither provider gives a calibrated
    confidence signal in this MVP, and fabricating one would violate the
    same "don't invent numbers" rule the rest of this project follows."""
    rows = [("named_risk_factor", name, "extracted_fact") for name in validated["named_risk_factors"]]
    rows.append(("risk_summary", validated["risk_summary"], "model_interpretation"))

    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute("DELETE FROM extracted_facts WHERE document_id = %s", (document_id,))
            for fact_type, fact_value, fact_class in rows:
                cur.execute(
                    """
                    INSERT INTO extracted_facts (document_id, chunk_id, fact_class, fact_type, fact_value)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (document_id, chunk_id, fact_class, fact_type, fact_value),
                )
    return len(rows)


def extract_facts_for_document(conn, provider, document_id) -> dict:
    """Returns {"status": "processed" | "empty", "facts": int}. Raises on
    an LLM-response parse/validation failure -- run() below counts that as
    a failure, not a silent skip."""
    chunk = pick_source_chunk(conn, document_id)
    if chunk is None:
        return {"status": "empty", "facts": 0}

    prompt = EXTRACTION_PROMPT.format(chunk_text=chunk["chunk_text"][:MAX_EXCERPT_CHARS])
    response = provider.generate([{"role": "user", "content": prompt}])
    validated = parse_and_validate(response.text)
    written = store_facts(conn, document_id, chunk["chunk_id"], validated)
    return {"status": "processed", "facts": written}


def run(document_ids: Optional[List] = None) -> dict:
    """document_ids overrides the pending-documents scan -- used by tests to
    scope a run to specific documents without touching the whole table;
    the CLI entrypoint always calls run() with no argument."""
    conn = psycopg.connect(settings.database_url, autocommit=True)
    provider = get_provider()
    pending = document_ids if document_ids is not None else fetch_pending_documents(conn)

    processed = 0
    skipped_empty = 0
    failed = 0
    facts_created = 0
    failures = []

    try:
        for document_id in pending:
            try:
                result = extract_facts_for_document(conn, provider, document_id)
            except Exception as exc:
                failed += 1
                logger.error("failed to extract facts for document_id=%s: %s", document_id, exc)
                failures.append({"document_id": str(document_id), "error": str(exc)})
                continue

            if result["status"] == "processed":
                processed += 1
                facts_created += result["facts"]
            else:
                skipped_empty += 1
    finally:
        conn.close()

    logger.info(
        "fact extraction complete: processed=%d facts_created=%d skipped_empty=%d failed=%d",
        processed, facts_created, skipped_empty, failed,
    )
    return {
        "documents_processed": processed,
        "facts_created": facts_created,
        "documents_skipped_empty": skipped_empty,
        "documents_failed": failed,
        "failures": failures,
    }


def main():
    configure_logging()
    result = run()
    logger.info("result: %s", result)


if __name__ == "__main__":
    main()
