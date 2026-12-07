# ProcureLens — Progress Checklist

Handoff doc for picking this project back up in a new session. Repo:
https://github.com/simrankhaira20/procurelens (private). Last commit as of this
checklist: `e911912`. Hard deadline: 12 focused engineering days total.

## ✅ Done

### Day 1 — Foundation
- [x] Repo scaffold, `.gitignore`, `requirements.txt`, `pytest.ini`
- [x] `docker-compose.yml` — Postgres + pgvector, verified live and healthy
- [x] `db/schema.sql` — single-schema design, applied and verified
- [x] `config/settings.py` — env loading, `MODEL_PROVIDER` (ollama default / anthropic opt-in)
- [x] Logging, pytest scaffold
- [x] GitHub repo created and connected (`gh` + Homebrew installed this session)

### Day 2 — USAspending ingestion
- [x] `connectors/base.py` — shared retry/backoff/pacing interface
- [x] `connectors/usaspending.py`
- [x] `pipeline/raw_store.py`, `pipeline/run_tracking.py`, `pipeline/ingest_runner.py`
- [x] **Real data ingested**: 500 USAspending contract awards (3 NAICS × 5 agencies × FY2023-2025, top 100/agency)
- [x] Idempotency proven live (re-run → 0 new rows)

### Day 3 — SEC EDGAR + structured model
- [x] `connectors/sec_edgar.py`
- [x] `pipeline/transform.py` — UEI-exact entity resolution (never merges different UEIs)
- [x] `pipeline/link_sec_suppliers.py` + `config/sec_links.yaml` — 13 hand-curated UEI→CIK links
- [x] 4 analytics views: `supplier_spend_summary`, `agency_spend_summary`, `naics_concentration` (HHI), `agency_naics_year_activity`
- [x] **Real data**: 185 suppliers, 5 agencies, 500 contracts, 11 real 10-Ks fetched from SEC EDGAR

### Reliability pass (Days 1-3)
- [x] `FetchFailure` structured failure type — SEC fetch failures now counted correctly (status reflects partial/failed accurately)
- [x] `documents.raw_record_id` FK, `documents.cik` column, `UNIQUE(sha256)` — real document traceability
- [x] Shared-CIK resolution via `pipeline/document_queries.py` (fixed the GD/Electric Boat bug)
- [x] Fiscal-year math fixed (`agency_naics_year_activity.fiscal_year`, Oct-Sep federal FY)
- [x] Per-record transactions in `transform.py` — malformed records no longer abort a whole run
- [x] Retry on `ConnectionError`/`Timeout` + `Retry-After` header support
- [x] HHI methodology for negative obligations (de-obligations excluded from numerator/denominator correctly)

### Day 4 — Document intelligence
- [x] `pipeline/text_extraction.py` — strips SEC's inline-XBRL hidden metadata
- [x] `pipeline/chunking.py` — section-aware, **exact-token-count** sizing (not char-based)
- [x] `pipeline/embeddings.py` — `BAAI/bge-small-en-v1.5`, 384-dim, L2-normalized
- [x] `pipeline/documents.py` — extract→chunk→embed→persist orchestration
- [x] `pipeline/retrieval.py` — pgvector cosine search, shared-CIK aware
- [x] **Real data**: 11 documents → 3,035 chunks, all embedded, idempotent rerun proven

### Day 5 — LLMProvider + AI tools + fact extraction
- [x] `service/llm_provider.py` — `LLMProvider`/`OllamaProvider`/`ClaudeProvider`, verified Claude is never constructed when `MODEL_PROVIDER=ollama`
- [x] `service/tools.py` — 5 tools (`get_supplier_profile`, `get_contract_spend`, `get_top_suppliers`, `get_supplier_concentration`, `search_supplier_documents`) + `call_tool()` dispatcher with argument validation
- [x] `service/queries.py` — the SQL behind every tool, `dataset_scope` disclosure built into results
- [x] `pipeline/fact_extraction.py` — named risk factors (`extracted_fact`) + risk summary (`model_interpretation`)

### Consolidated Day 4+5 quality pass
- [x] Token-exact chunk sizing fix (found & fixed a real tokenizer quirk: WordPiece's `max_input_chars_per_word=100` collapse-to-`[UNK]` bug)
- [x] Section-heading context in passage embeddings (`build_passage_input`), proven to change retrieval ranking
- [x] Dataset-scope + date-semantics caveats in 4 tool outputs (not just the README)
- [x] Full tool-argument validation before SQL dispatch (`ToolArgumentError`)
- [x] Malformed Ollama tool-call arguments handled safely (no crashes)

### Final Day 4/5 edge-case fixes
- [x] Overlap now survives the full oversized-paragraph fallback chain (sentence/word/hard-character), not just paragraph-level flushes — hard-character overlap clamped to `MAX_SAFE_WORD_CHARS // 4` to guarantee forward progress
- [x] Sentence/word splitting preserves the REAL source separator (tab, double space) via capturing-group regex splits instead of silently normalizing to a fixed `" "` joiner — docstrings corrected to not overclaim exact reproduction where overlap duplication is intentional
- [x] `pipeline/documents.py::_safe_passage_input()` re-validates `build_passage_input`'s actual output against `MAX_SEQ_TOKENS` before every embed call (not just trusting the fixed 40-token label reserve); falls back to body-only on overflow, raises loudly if even that's oversized
- [x] Restored `test_text_before_first_heading_has_no_section_label` (dropped in an earlier rewrite) + preamble-retention and boilerplate-filtering tests
- [x] Real corpus reprocessed: 3,035 chunks (up from 3,023), retrieval re-verified (similarity scores held/improved)

### Tests
- [x] **222/222 passing** — up from 208 (+14 new tests this pass), all actually executed, not just written

## ⏳ Not done yet

### Immediate blocker to resolve first
- [ ] **Install Ollama** (`https://ollama.com`, then `ollama pull llama3.1:8b`) — not installed on this machine. Until then:
  - `pipeline/fact_extraction.py` has never run against a real LLM (`extracted_facts` table is empty — 0 rows)
  - The AI assistant (Day 6) can't be live-tested either
  - Alternative: set `MODEL_PROVIDER=anthropic` + `ANTHROPIC_API_KEY` for a small real-cost proof instead — your call, previously deferred

### Day 6 — AI assistant + dashboard (pages 1-2)
- [ ] Provider-agnostic tool-calling loop (consumes `service/tools.py` + `service/llm_provider.py`)
- [ ] Citation composition from tool results
- [ ] Streamlit: Executive Overview page
- [ ] Streamlit: Supplier Intelligence page

### Day 7 — Dashboard (pages 3-4) + polish
- [ ] Streamlit: Document Intelligence page
- [ ] Streamlit: AI Assistant page
- [ ] Visual consistency pass across all 4 pages

### Day 8 — Optional, time-boxed (cut first if behind schedule)
- [ ] 1-2 MCP tools reusing `service/` functions
- [ ] One Airflow DAG wrapping the existing `pipeline/` CLI scripts

### Day 9 — Testing & fixes
- [ ] End-to-end verification once the assistant/dashboard exist
- [ ] Revisit the real-Ollama-run gap above

### Day 10 — Docs, demo, decisions
- [ ] Screenshots, demo script, screen recording
- [ ] **Revisit hosting decision** (deferred earlier): Streamlit Community Cloud + Neon (free managed Postgres) + Claude for that instance only, vs. repo + recording only — Ollama can't run on free hosts either way
- [ ] Final README pass

## Known, documented, intentionally-not-fixed issues (don't re-discover these — read first)

- **USAspending award-date scope**: 403/500 contracts have `award_date` outside FY2023-2025 because USAspending's ingestion filter matches award *activity*, not original signing date. Matters once Day 6+ builds trend charts on `agency_naics_year_activity`. See README "Discovered scope caveat."
- **HHI methodology**: de-obligations (negative `obligated_value`) are excluded from both numerator and denominator per-NAICS; a NAICS where every supplier nets ≤0 is omitted from `naics_concentration` entirely. Documented in README.
- **5/500 contracts** have `obligated_value` > `potential_value` — real USAspending data quality issue, preserved as-is, documented.
- **Fact extraction is single-excerpt**: `pick_source_chunk` picks ONE chunk per document (risk-labeled preferred, else longest). Not a full-document analysis. Documented in `pipeline/fact_extraction.py`.
- **`documents.supplier_id` is always NULL** for SEC-sourced documents by design — `cik` is the real join key (a CIK can map to multiple suppliers, e.g. GD/Electric Boat).

## Quick orientation commands for next session

```bash
cd ~/ai-market-intelligence
docker compose up -d                          # bring Postgres back up
source .venv/bin/activate
pytest -q                                      # should show 222 passed
git log --oneline -10                          # recent history
```
