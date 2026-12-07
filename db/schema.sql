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

CREATE TABLE documents (
    document_id     uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    supplier_id      uuid REFERENCES suppliers(supplier_id),
    document_type     text NOT NULL,            -- '10-K' for the MVP
    source_url          text,
    sha256                text,
    retrieved_at           timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE document_chunks (
    chunk_id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id       uuid NOT NULL REFERENCES documents(document_id),
    section_label       text,
    chunk_index           int NOT NULL,
    chunk_text              text NOT NULL,
    embedding                 vector(384),       -- BAAI/bge-small-en-v1.5
    created_at                 timestamptz NOT NULL DEFAULT now()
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
