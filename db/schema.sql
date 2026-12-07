-- Supplier & Procurement Intelligence Platform
-- Single-schema MVP design (see README.md / architecture doc for the layering rationale).
-- Applied automatically on first container start via docker-entrypoint-initdb.d.

CREATE EXTENSION IF NOT EXISTS vector;

-- ---------------------------------------------------------------------------
-- Ingestion tracking
-- ---------------------------------------------------------------------------

CREATE TABLE ingestion_runs (
    run_id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_name       text NOT NULL,              -- 'usaspending' | 'sec_edgar'
    window_start      timestamptz,
    window_end        timestamptz,
    started_at        timestamptz NOT NULL DEFAULT now(),
    finished_at       timestamptz,
    status            text NOT NULL DEFAULT 'running'
                        CHECK (status IN ('running', 'success', 'partial', 'failed')),
    records_fetched   int NOT NULL DEFAULT 0,
    records_failed    int NOT NULL DEFAULT 0,
    errors            jsonb NOT NULL DEFAULT '[]'::jsonb,   -- sampled failures; no separate failures table
    config_snapshot   jsonb                                  -- exact filter/config used, for reproducibility
);

-- Immutable, append-only source log. Idempotency and safe reprocessing both come from
-- content_hash: an unchanged payload never produces a second row for the same source record.
CREATE TABLE raw_records (
    id                 bigserial PRIMARY KEY,
    source_name        text NOT NULL,
    source_record_id   text NOT NULL,              -- the source's own ID (award id, CIK, etc.)
    run_id             uuid REFERENCES ingestion_runs(run_id),
    payload            jsonb NOT NULL,              -- verbatim API response
    content_hash       text NOT NULL,               -- sha256(payload)
    retrieved_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source_name, source_record_id, content_hash)
);

CREATE INDEX idx_raw_records_source_lookup ON raw_records (source_name, source_record_id);
CREATE INDEX idx_raw_records_run ON raw_records (run_id);

-- ---------------------------------------------------------------------------
-- Core business entities
-- ---------------------------------------------------------------------------

CREATE TABLE agencies (
    agency_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name           text NOT NULL,
    agency_code    text UNIQUE,                   -- CGAC / toptier code from USAspending
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE suppliers (
    supplier_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    canonical_name  text NOT NULL,
    uei             text UNIQUE,                  -- Unique Entity Identifier (post-2022 federal standard)
    cik             text,                          -- SEC identifier, nullable, usually set via supplier_external_links
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

-- Deliberately small and honest: a handful of hand-confirmed supplier -> SEC CIK links for
-- the MVP's demo suppliers. match_method = 'manual' until/unless an automated matcher is built.
CREATE TABLE supplier_external_links (
    supplier_id     uuid NOT NULL REFERENCES suppliers(supplier_id),
    cik             text NOT NULL,
    match_method    text NOT NULL DEFAULT 'manual'
                        CHECK (match_method IN ('manual', 'fuzzy', 'exact')),
    confidence      numeric,
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (supplier_id, cik)
);

CREATE TABLE contracts (
    contract_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_award_id     text NOT NULL UNIQUE,
    supplier_id          uuid REFERENCES suppliers(supplier_id),
    agency_id             uuid REFERENCES agencies(agency_id),
    naics_code             text,
    psc_code                text,
    description              text,
    potential_value          numeric,   -- ceiling incl. unexercised options. NOT revenue.
    obligated_value           numeric,   -- actually obligated to date. NOT cash received.
    period_start               date,
    period_end                  date,
    award_date                   date,
    source_record_id              bigint REFERENCES raw_records(id),
    created_at                     timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_contracts_supplier ON contracts (supplier_id);
CREATE INDEX idx_contracts_agency ON contracts (agency_id);
CREATE INDEX idx_contracts_naics ON contracts (naics_code);
CREATE INDEX idx_contracts_award_date ON contracts (award_date);

-- ---------------------------------------------------------------------------
-- Document intelligence
-- ---------------------------------------------------------------------------

-- supplier_id is nullable BY DESIGN and stays NULL for every CIK-linked (SEC)
-- document: a CIK can map to more than one supplier (e.g. General Dynamics
-- Information Technology and Electric Boat Corporation both file under GD's
-- CIK), and picking one of them as "the" owner would be arbitrary. `cik` is
-- the real join key for these documents -- resolve "documents for supplier X"
-- via supplier_external_links.cik, not documents.supplier_id. supplier_id
-- remains available for a future document source that genuinely belongs to
-- exactly one supplier with no ambiguity.
CREATE TABLE documents (
    document_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    supplier_id      uuid REFERENCES suppliers(supplier_id),
    cik               text,                     -- the real join key for SEC-sourced documents
    document_type      text NOT NULL,            -- '10-K' for the MVP
    source_url           text,
    sha256                 text,
    raw_record_id           bigint REFERENCES raw_records(id),  -- -> raw_records.payload.html
    retrieved_at              timestamptz NOT NULL DEFAULT now(),
    UNIQUE (sha256)
);

-- Chunks are keyed (document_id, chunk_index); reprocessing a document
-- deletes its existing chunks first (one transaction) then re-inserts, so a
-- rerun never duplicates and a changed document's old chunks are fully
-- replaced, not silently retained alongside stale ones. If the document's
-- underlying content actually changes, run_ingest_sec_edgar creates a NEW
-- documents row (new sha256) rather than mutating the old one, so the old
-- document_id's chunks remain correctly associated with that prior version.
CREATE TABLE document_chunks (
    chunk_id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id       uuid NOT NULL REFERENCES documents(document_id),
    section_label       text,
    chunk_index           int NOT NULL,
    chunk_text              text NOT NULL,
    embedding                 vector(384),       -- BAAI/bge-small-en-v1.5
    created_at                 timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, chunk_index)
);

CREATE INDEX idx_document_chunks_document ON document_chunks (document_id);
CREATE INDEX idx_document_chunks_embedding ON document_chunks
    USING hnsw (embedding vector_cosine_ops);

-- fact_class is the mechanism that keeps a model's interpretation from silently becoming
-- a verified fact: every row starts as one or the other, and validation_status starts pending.
CREATE TABLE extracted_facts (
    fact_id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id          uuid NOT NULL REFERENCES documents(document_id),
    chunk_id               uuid REFERENCES document_chunks(chunk_id),
    fact_class                text NOT NULL
                                CHECK (fact_class IN ('extracted_fact', 'model_interpretation')),
    fact_type                   text NOT NULL,
    fact_value                    text,
    confidence                      numeric,
    validation_status                 text NOT NULL DEFAULT 'pending'
                                        CHECK (validation_status IN ('pending', 'validated', 'rejected')),
    created_at                           timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- Analytics views (Day 3). Every metric here has one definition, used
-- everywhere it's needed -- nothing downstream recomputes these differently.
-- ---------------------------------------------------------------------------

-- Per-supplier spend rollup.
-- total_potential_value = sum of contract ceilings (incl. unexercised options).
-- total_obligated_value  = sum of amounts actually obligated to date.
-- NEITHER is revenue or cash received by the supplier -- both are government
-- commitment figures. See README "Metric definitions".
CREATE VIEW supplier_spend_summary AS
SELECT
    s.supplier_id,
    s.canonical_name,
    s.uei,
    count(c.contract_id)                   AS award_count,
    count(DISTINCT c.agency_id)             AS distinct_agencies,
    coalesce(sum(c.potential_value), 0)     AS total_potential_value,
    coalesce(sum(c.obligated_value), 0)     AS total_obligated_value
FROM suppliers s
LEFT JOIN contracts c ON c.supplier_id = s.supplier_id
GROUP BY s.supplier_id, s.canonical_name, s.uei;

-- Per-agency spend rollup, same value-definition caveats as above.
CREATE VIEW agency_spend_summary AS
SELECT
    a.agency_id,
    a.name,
    a.agency_code,
    count(c.contract_id)                   AS award_count,
    count(DISTINCT c.supplier_id)           AS distinct_suppliers,
    coalesce(sum(c.potential_value), 0)     AS total_potential_value,
    coalesce(sum(c.obligated_value), 0)     AS total_obligated_value
FROM agencies a
LEFT JOIN contracts c ON c.agency_id = a.agency_id
GROUP BY a.agency_id, a.name, a.agency_code;

-- Supplier concentration per NAICS code, as the Herfindahl-Hirschman Index
-- (HHI) on obligated-value share. Standard 0-10000 scale: sum of each
-- supplier's percentage-share-squared. Textbook bands: <1500 unconcentrated,
-- 1500-2500 moderately concentrated, >2500 highly concentrated. Computed
-- from obligated_value (money actually committed), not potential_value.
--
-- Negative-obligation methodology (de-obligations can make a supplier's or
-- even a whole category's net obligated total negative or zero):
--   - A supplier whose NET obligated total within a NAICS is <= 0 has no
--     meaningful "market share" (a negative share has no percentage
--     interpretation) and is EXCLUDED from that NAICS's numerator AND
--     denominator -- not zeroed-out-but-counted, not converted to positive.
--   - If every supplier in a NAICS nets to <= 0 (so there is no positive
--     denominator to divide by), the whole NAICS code is EXCLUDED from this
--     view rather than emitting a misleading or divide-by-zero HHI.
--   - This means total_obligated_value here is the sum of only the
--     POSITIVE-net suppliers, not the literal sum of every contract's
--     obligated_value for that NAICS -- those two numbers can legitimately
--     differ when de-obligations are present. See README "Concentration
--     methodology".
CREATE VIEW naics_concentration AS
WITH naics_supplier_totals AS (
    SELECT
        c.naics_code,
        c.supplier_id,
        sum(c.obligated_value) AS supplier_obligated
    FROM contracts c
    WHERE c.naics_code IS NOT NULL AND c.obligated_value IS NOT NULL
    GROUP BY c.naics_code, c.supplier_id
    HAVING sum(c.obligated_value) > 0
),
naics_totals AS (
    SELECT naics_code, sum(supplier_obligated) AS naics_total
    FROM naics_supplier_totals
    GROUP BY naics_code
)
SELECT
    t.naics_code,
    n.naics_total          AS total_obligated_value,
    count(*)               AS supplier_count,
    round(sum(
        power(100.0 * t.supplier_obligated / n.naics_total, 2)
    ), 1)                  AS hhi
FROM naics_supplier_totals t
JOIN naics_totals n ON n.naics_code = t.naics_code
WHERE n.naics_total > 0
GROUP BY t.naics_code, n.naics_total;

-- Award activity by agency, NAICS code, and US FEDERAL FISCAL YEAR of
-- award_date (FY runs Oct 1 - Sep 30; e.g. an award dated 2023-10-15 is
-- FY2024, not FY2023 -- calendar year + 1 for an Oct/Nov/Dec award_date).
-- The base table for "which agencies are increasing spend in a category"
-- questions. Year-over-year deltas are computed where needed (dashboard/
-- assistant), not baked into this view, since "trend" depends on which
-- years are being compared.
CREATE VIEW agency_naics_year_activity AS
SELECT
    a.agency_id,
    a.name                                        AS agency_name,
    c.naics_code,
    (CASE WHEN extract(MONTH FROM c.award_date) >= 10
          THEN extract(YEAR FROM c.award_date) + 1
          ELSE extract(YEAR FROM c.award_date)
     END)::int                                    AS fiscal_year,
    count(c.contract_id)                          AS award_count,
    coalesce(sum(c.obligated_value), 0)           AS total_obligated_value
FROM contracts c
JOIN agencies a ON a.agency_id = c.agency_id
WHERE c.award_date IS NOT NULL
GROUP BY a.agency_id, a.name, c.naics_code,
    (CASE WHEN extract(MONTH FROM c.award_date) >= 10
          THEN extract(YEAR FROM c.award_date) + 1
          ELSE extract(YEAR FROM c.award_date)
     END);
