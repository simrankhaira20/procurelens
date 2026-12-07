# ProcureLens

**AI-powered supplier & procurement intelligence over real federal contract and SEC filing data.**

An AI-powered business intelligence platform over U.S. federal procurement data. It ingests
real contract award data (USAspending) and real public company filings (SEC EDGAR), resolves
supplier identity across both, and answers business questions with citation-backed answers over
a combination of SQL analytics and document retrieval (pgvector). The LLM behind those answers
is swappable — a local Ollama model by default, Anthropic Claude as an optional upgrade — so the
whole project runs and demos with zero API spend.

Portfolio project. Built end-to-end in a focused 8-10 day effort, hard cap 12 days. See
"Status" below for exactly what's implemented, tested, or still to come — nothing in this
README describes functionality that hasn't actually been built and run.

## Why this vertical

The demo data slice is federal IT & professional services procurement (NAICS 541512, 541330,
541611) across five agencies (DoD, DHS, VA, HHS, GSA), FY2023-2025. That vertical was chosen
deliberately: its largest contractors (Leidos, SAIC, Accenture Federal, Booz Allen, CACI, ...)
are almost all public companies, which is what makes linking USAspending contract data to SEC
EDGAR filings for the same supplier actually feasible in a focused build, without a general
entity-resolution system.

## Architecture

```
USAspending API ──┐
                   ├──> connectors/ ──> raw_records (Postgres, JSONB, append-only)
SEC EDGAR     ─────┘                         │
                                              v
                                   suppliers / agencies / contracts
                                   documents / document_chunks (pgvector) / extracted_facts
                                              │
                                              v
                              service/  (the only place SQL/retrieval logic lives)
                                   │                    │
                                   v                    v
                             Streamlit dashboard   AI assistant (tool-calling loop)
                                                         │
                                                 LLMProvider interface
                                                   │              │
                                            OllamaProvider   ClaudeProvider
                                            (default,          (optional,
                                             zero-cost)          ANTHROPIC_API_KEY)
                                                         │
                                           (optional) MCP server, same service/ functions
```

One Postgres schema, one shared Python service layer underneath every surface (dashboard,
assistant, and the optional MCP server) so a metric is defined once and reused, never
reimplemented per surface. The tool definitions and dispatch logic are identical regardless
of which `LLMProvider` is selected — only the provider adapter changes.

## Status

Legend: ✅ built & tested · 🔧 in progress · ⏳ not started · 🧩 optional (cut first if the
schedule is tight) · 🗺️ architecturally supported, not built for the MVP

| Day | Scope | Status |
|---|---|---|
| 1 | Foundation — repo, Docker Compose, schema, config, logging, test scaffold | ✅ |
| 2 | USAspending connector + ingestion | ✅ |
| 3 | SEC EDGAR connector + structured model (suppliers/agencies/contracts) + analytics views | ✅ |
| 4 | Document pipeline — extraction, section-aware chunking, local embeddings, pgvector retrieval | ✅ |
| 5 | Fact extraction + `LLMProvider` interface (Ollama + Claude) + tool definitions | 🔧 code done, tested against mocked providers — not yet run against a real LLM (see below) |
| 6 | AI assistant (provider-agnostic) + Executive Overview / Supplier Intelligence pages | ⏳ |
| 7 | Document Intelligence / AI Assistant pages + visual polish | ⏳ |
| 8 | 🧩 MCP tools and/or one Airflow DAG | ⏳ |
| 9 | Testing & fixes | ⏳ |
| 10 | Docs, screenshots, recording | ⏳ |

Not implemented in the MVP, by design (see architecture review for rationale): SAM.gov
connector, PDF/OCR ingestion, full obligation-modification history, automated (non-manual)
entity-resolution crosswalk at scale. 🗺️

## Metric definitions (read this before trusting any number)

- **`potential_value`** — the contract's ceiling, including unexercised options. This is the
  maximum the government *could* obligate. It is **not** revenue and **not** cash paid.
- **`obligated_value`** — the amount actually obligated to date. Still not revenue: it's money
  committed by the government, not money received or recognized by the supplier.
- Every dashboard figure states which of the two it's using.
- **Known source data quality issue**: in 5 of 500 ingested contracts (1%), USAspending's own
  `base_and_all_options` (our `potential_value`) is *lower* than `total_obligation` (our
  `obligated_value`) — logically backwards for a ceiling. This is upstream data quality (agency
  reporting, not a bug in this pipeline) and the raw values are preserved as-is rather than
  "corrected," since correcting would mean guessing at a true number nobody here has. Analytics
  built on `obligated_value` are unaffected; anything summing `potential_value` as a true ceiling
  should know ~1% of rows won't actually bound their own obligated figure.
- Supplier identity is resolved by exact UEI match only. Different UEIs are never merged even
  when the registered name is identical — this dataset has two distinct UEIs both legally named
  "BOOZ ALLEN HAMILTON INC" and stays as two separate supplier rows, by design.
- **`fiscal_year`** in `agency_naics_year_activity` is the US federal fiscal year (Oct 1 - Sep
  30), not the calendar year — an award dated 2023-10-15 is FY2024. Calendar year + 1 for an
  Oct/Nov/Dec award_date, calendar year otherwise.
- **Discovered scope caveat**: USAspending's `time_period` filter matches on award *activity*
  within FY2023-2025, not on when the award was originally signed. 403 of the 500 ingested
  contracts (81%) have an `award_date` (original signing) before FY2023 — some as early as 1998
  — because an old award with a recent modification still matches the filter. This means
  `agency_naics_year_activity`, grouped by the *original* award_date's fiscal year, will show
  activity scattered across decades, not a clean FY2023-2025 comparison. Worth a decision before
  building trend charts on top of it: group by a different date (e.g. the ingestion window) or
  filter the view to FY2023-2025 explicitly. Not fixed here — found during the Day 1-3
  reliability pass, out of that pass's scope.
- **Concentration (HHI) methodology**: de-obligations can make a supplier's or an entire
  category's net obligated total negative. A supplier netting to <= 0 within a NAICS has no
  defensible "market share" and is excluded from both the numerator and denominator (not
  zeroed-out-but-counted, not converted positive). If every supplier in a NAICS nets to <= 0,
  the whole NAICS is omitted from `naics_concentration` rather than emitting a misleading or
  divide-by-zero value.

## Model provider

The AI assistant (Day 5+) is built behind a small `LLMProvider` interface — one method,
`generate(messages, tools) -> LLMResponse` — with two implementations. Both receive the same
tool schemas and the same `service/` functions; only the adapter talking to the model differs.

| | `ollama` (default) | `anthropic` (optional) |
|---|---|---|
| Cost | Free, fully local | Pay-per-token |
| Setup | Install [Ollama](https://ollama.com), `ollama pull llama3.1:8b` | Set `ANTHROPIC_API_KEY` |
| Tool-calling | Supported by Ollama's `/api/chat` for tool-capable models; smaller local models are more prone to malformed arguments or skipping a needed tool call than Claude | Native, generally more reliable with multi-step tool chains |
| Answer quality | Good enough for structured lookups; expect shorter, less nuanced synthesis on open-ended questions | Stronger synthesis and citation composition, especially combining multiple tool results |

Those quality claims are still provisional: Day 5 built `service/llm_provider.py` and
verified it against mocked HTTP (Ollama) and a mocked Anthropic client (Claude) — including a
dedicated test (`test_ollama_provider_never_touches_anthropic`) proving `ClaudeProvider` is
never constructed when `MODEL_PROVIDER=ollama`, not merely unused. What's **not** yet verified
is real tool-calling quality on either backend: this machine doesn't have Ollama installed, so
`pipeline/fact_extraction.py` (the first real consumer of this interface) hasn't run against a
live model yet. The table above will be corrected once it has. Switch providers with one setting:

```bash
MODEL_PROVIDER=ollama      # or: anthropic
```

### AI tools (Day 5)

`service/tools.py` defines 5 tools in Anthropic's native shape (`service/llm_provider.py`
translates to Ollama's function-calling format internally, so the tool definitions themselves
are provider-agnostic): `get_supplier_profile`, `get_contract_spend`, `get_top_suppliers`,
`get_supplier_concentration`, `search_supplier_documents`. Every one is backed by a plain SQL
query in `service/queries.py` — the model picks which tool to call and interprets the
structured result; it never computes a number itself. `service/tools.call_tool(conn, name,
arguments)` dispatches by name; the Day 6 assistant loop and the optional Day 8 MCP server both
call into these same functions, so a metric can't silently diverge between surfaces.

`pipeline/fact_extraction.py` extracts a small, fixed set of facts per document — 2-4 named
risk factors (`fact_class='extracted_fact'`, literally stated in the source excerpt) plus one
synthesized risk summary (`fact_class='model_interpretation'`) — via `get_provider()`, so it
runs on Ollama at zero cost by default. No confidence score is stored: neither provider gives
a calibrated signal in this MVP, and fabricating one would break the same "don't invent
numbers" rule the rest of this project follows.

## Local setup

Requires Docker Desktop (for Postgres + pgvector), Python 3.9+, and — for the AI assistant on
its default, zero-cost provider — [Ollama](https://ollama.com) with a model pulled locally
(`ollama pull llama3.1:8b`). Anthropic is optional; only needed if you set
`MODEL_PROVIDER=anthropic`.

```bash
cp .env.example .env
docker compose up -d
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pytest
```

### Running ingestion

```bash
python -m pipeline.run_ingest_usaspending
```

Reads `config/demo_slice.yaml` (3 NAICS codes x 5 agencies x FY2023-2025, capped at the top
100 awards by value per agency — a full run is ~500 awards, ~10 minutes against the live API).
Safe to re-run: unchanged awards are deduplicated via `content_hash`, so re-running doesn't
create duplicate rows. For a fast dev smoke run: `--max-awards-per-agency 5`.

Then build the structured model and pull SEC filings for the linked public suppliers:

```bash
python -m pipeline.transform              # raw USAspending payloads -> suppliers/agencies/contracts
python -m pipeline.link_sec_suppliers      # applies config/sec_links.yaml (hand-curated UEI -> CIK)
python -m pipeline.run_ingest_sec_edgar    # fetches each linked company's latest 10-K
```

Then process the fetched filings into searchable chunks:

```bash
python -m pipeline.run_process_documents   # extract -> chunk -> embed -> store, every pending document
```

Safe to re-run: documents that already have chunks are skipped. First run downloads the
embedding model (~130MB, one-time, cached at `~/.cache/huggingface/hub` or `$HF_HOME`) — every
run after that loads from the local cache, no network call for the model itself.

Then extract structured facts (runs on Ollama at zero cost by default — requires
[Ollama](https://ollama.com) installed and running with `OLLAMA_MODEL` pulled):

```bash
python -m pipeline.run_fact_extraction     # extract named risk factors + a risk summary per document
```

`pytest` includes integration tests that require the Postgres container to be up and healthy
(`docker compose ps` should show it as `healthy`) — they verify the schema that actually
applied, not just that `db/schema.sql` parses.

## Document pipeline (Day 4)

`pipeline/text_extraction.py` strips SEC EDGAR's inline-XBRL HTML down to clean text —
confirmed by inspecting real stored payloads that narrative text is interleaved with hidden
`<... style="display:none">` XBRL metadata, which is explicitly stripped rather than left for
BeautifulSoup's default `get_text()` to garble into the output.

`pipeline/chunking.py` splits on the document's own Item headings ("Item 1. Business", "Item
1A. Risk Factors", ...) as the real section boundaries, then further splits an oversized
section by paragraph with modest overlap. **Chunk size deviates from the commonly-cited
800-1,200 token guidance on purpose**: `BAAI/bge-small-en-v1.5` has a hard 512-token
`max_seq_length`, verified directly against the loaded model. A 1,000-token chunk would be
silently truncated by the embedding model at roughly the halfway point — the stored
`chunk_text` would still be the full chunk, but its embedding would only represent the first
half. Measured empirically against the real extracted text with the actual tokenizer
(~5.3 chars/token for this content), chunks target 2,600 characters (~490 tokens) — the
largest size that stays safely under the model's real ceiling.

`pipeline/embeddings.py` wraps `sentence-transformers` for `BAAI/bge-small-en-v1.5` — 384-dim,
L2-normalized vectors, loaded once per process. Passages are embedded as-is; queries get bge's
recommended retrieval instruction prefix (its documented asymmetric usage).

`pipeline/retrieval.py` does pgvector cosine-distance search over `document_chunks`, with an
optional `supplier_id` filter resolved through `supplier_external_links.cik` — the same join as
`pipeline/document_queries.py` — so it works correctly even for a CIK shared by two suppliers
(General Dynamics Information Technology and Electric Boat Corporation both correctly surface
the same GD 10-K).

## Repository layout

```
db/schema.sql           single-schema DDL + analytics views, applied automatically on first init
config/                 settings, logging, demo_slice.yaml (data scope), sec_links.yaml (SEC linkage)
connectors/             base.py (shared retry/backoff/pacing), usaspending.py, sec_edgar.py
pipeline/                ingest_runner.py (shared fetch/store/track loop), raw_store.py, run_tracking.py,
                         transform.py (entity resolution), link_sec_suppliers.py, document_queries.py
                         (documents-for-supplier via shared CIK), text_extraction.py, chunking.py,
                         embeddings.py, documents.py (chunk/embed orchestration), retrieval.py,
                         fact_extraction.py, CLI entrypoints
service/                 llm_provider.py (Ollama/Claude adapters), tools.py (5 tool schemas + dispatch),
                         queries.py (the SQL behind every tool)
dashboard/                (Day 6+) Streamlit app, 4 pages
mcp_server/                (Day 8, optional) 1-2 read-only MCP tools over service/
airflow/                    (Day 8, optional) one DAG wrapping the pipeline/ CLI scripts
tests/
```

## Example business questions (target — being validated as pages ship)

- Which suppliers are receiving the highest contract award value in federal IT services?
- How concentrated is spend across suppliers in this slice (HHI)?
- Which agencies are increasing award activity year over year?
- What do a supplier's SEC filings say about the business line matching their federal work?
