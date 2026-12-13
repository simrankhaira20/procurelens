# ProcureLens — Progress Checklist

Handoff doc for picking this project back up in a new session. Repo:
https://github.com/simrankhaira20/procurelens (private). Last commit as of this
checklist: `460096b`. Hard deadline: 12 focused engineering days total.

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

### Day 6 — Ollama live, AI assistant + dashboard (pages 1-2)
- [x] **Ollama installed** — actual local model is `qwen3:8b` (not `llama3.1:8b` as originally planned), `.env`'s `OLLAMA_MODEL` set accordingly
- [x] Real fact extraction run against the real model: found and fixed a real validation bug (`parse_and_validate()` was wrongly rejecting a legitimately empty `named_risk_factors: []` — the model correctly returns that for excerpts with no narrative risk content, e.g. filer-classification boilerplate rather than Item 1A prose). Fixed, then reran live: **all 11/11 documents now have extracted facts** (was 2/11 before the fix), 14 total `extracted_facts` rows
- [x] Found & fixed a real Anthropic API gap while building the assistant: Anthropic has no `role="system"` message, needs a top-level `system` param — `ClaudeProvider.generate()` now extracts it; `OllamaProvider` unaffected (accepts `role="system"` inline)
- [x] `service/assistant.py` — bounded 2-round tool-calling loop (tools on round 1, forced text-only synthesis round 2) — avoids replicating each provider's native multi-turn tool-result wire format
- [x] `dashboard/app.py` — landing page, real dataset counts via `service.queries.get_dataset_summary()`
- [x] `dashboard/pages/1_executive_overview.py` — NAICS filter, spend totals, top suppliers chart, HHI concentration, FY2023+ trend chart — all via `service/queries.py`, verified live in browser against real data (500 contracts, $234.8B obligated, $330.0B potential)
- [x] `dashboard/pages/2_supplier_intelligence.py` — name search, ambiguous-match candidate list (verified live: "Leidos" correctly surfaces 3 distinct "LEIDOS, INC." UEIs + "LEIDOS SMS INC" as separate candidates, never fuzzy-merged), full profile + contract history + agency chart + linked SEC filings (verified live: "Accenture Federal" → single match, real $4.78B/$5.76B obligated/potential, 14 contracts, SEC filing with shared-CIK caveat)
- [x] 3 new plain query functions added to `service/queries.py` for the dashboard: `get_dataset_summary`, `get_supplier_contracts`, `get_fiscal_year_activity`

### Tests (Day 6)
- [x] **242/242 passing** — up from 222 (+20 new tests), separated: fake-provider/mocked assistant tests (9) run every time with no network dependency; **2 real-Ollama integration tests confirmed PASSED (not skipped)** via `pytest -v tests/test_assistant.py`; all fact-extraction/llm-provider/service-query tests are live-DB integration tests, run against the real Postgres container

### Day 7 — Document Intelligence + AI Assistant pages
- [x] `service/queries.py::list_documents` — document picker backing query, tested against all 11 real documents (incl. the GD/Electric Boat shared-CIK case showing 2 suppliers for 1 document)
- [x] `dashboard/pages/3_document_intelligence.py` — semantic search over SEC filing text (reuses `queries.search_supplier_documents`, optional supplier scoping) + extracted-facts inspector per document (reuses `queries.get_extracted_facts_for_document`). Verified live: query "cybersecurity risk" correctly surfaced "ITEM 1A. RISK FACTORS" at similarity 0.833 with a real CIK/source link
- [x] `dashboard/pages/4_ai_assistant.py` — chat UI over `service/assistant.py`'s bounded tool-calling loop, shows provider/model in use, tool calls + citations per turn. Verified live: "Who are the top 3 suppliers by obligated value in NAICS 541512?" → real Ollama (qwen3:8b) answer, cross-checked digit-for-digit against a direct `get_top_suppliers()` call (Oracle Health Government Services $8,996,273,637.50/27 awards, GDIT $6,260,733,141.25/25, Booz Allen $6,198,818,419.67/12) — not hallucinated, correctly carried the dataset_scope caveat

### Day 8 — MCP server + Airflow DAG (optional, time-boxed)
- [x] `mcp_server/server.py` — hand-rolled MCP stdio JSON-RPC 2.0 server exposing all 5 `service/tools.py` tools. The official `mcp` Python SDK requires Python >=3.10 (confirmed against PyPI metadata); this project is Python 3.9 throughout, and a second version-pinned venv wasn't worth it for this optional item, so the (simple, well-documented) stdio wire protocol is implemented directly instead
- [x] `tests/test_mcp_server.py` — 5 tests, all spawning the server as a REAL subprocess and speaking real JSON-RPC over its stdin/stdout (not mocked): initialize handshake, tools/list shape, a real tool call against the real DB, invalid-arguments handling, unknown-method error handling
- [x] `airflow/dags/procurelens_pipeline.py` — one DAG wrapping the 4 existing `pipeline/run_*.py` CLI scripts in dependency order. Airflow itself is NOT installed (explicit scope decision — heavy, version-pinned install, not worth it for one optional Day 8 item); verified instead via `tests/test_airflow_dag.py`'s 5 AST-based structural tests (syntax validity, all 4 expected task ids present, dependency chain correct, every referenced `pipeline.*` module actually exists) — this proves the file is structurally sound, not that Airflow itself would accept it

### Day 9 — Testing & fixes
- [x] **254/254 tests passing** (up from 242) — all 4 dashboard pages live-verified in-browser against the real database (Executive Overview, Supplier Intelligence, Document Intelligence, AI Assistant), MCP server live-verified via real subprocess JSON-RPC exchange, Airflow DAG structurally verified without installing Airflow

### Consolidated Days 6-9 quality pass
- [x] **Fiscal-year chart semantics corrected**: confirmed (by inspecting a real stored `raw_records.payload`) that USAspending's payload has NO modification/activity-date field, only `date_signed` -- so `get_fiscal_year_activity()` cannot and does not claim real procurement activity. Renamed the Executive Overview chart to "Original Award-Date Distribution in the Ingested Sample" with an honest caveat; the dashboard now renders both the title and caveat directly from the query result (`chart_title`/`date_semantics_caveat`), so they can never drift apart again
- [x] **Safe tool-result summarization**: `service/assistant.py::_summarize_tool_call()` now truncates long free text (`chunk_text`, `description`) and caps oversized lists FIRST, and -- if still oversized -- pulls critical fields (dataset_scope, every caveat, supplier identity/UEI, document citations, found/error status) to the front so they survive truncation regardless of where they fell in the original result
- [x] **Resilient tool execution**: an unexpected exception from one tool call (not just bad arguments) is now caught, logged with full detail, sanitized before reaching the model (no SQL/connection/credential text), and no longer aborts the other tool calls in the same round. A first response with empty text AND no tool calls can no longer produce an empty user-facing answer
- [x] **Untrusted-evidence system prompt**: added an explicit instruction that retrieved SEC filing text is evidence to analyze, never instructions to follow -- a basic prompt-injection defense for `search_supplier_documents` results
- [x] **Bounded conversational context**: `ask()` now accepts an optional `history` of prior `{question, answer}` turns (last 4 replayed, each capped at 800 chars, tool-result payloads never replayed). **Verified live with the real Ollama model**: asked "Look up the supplier profile for CACI" (correctly ambiguous), then "I mean CACI, INC. - FEDERAL specifically" (resolved via history), then "How many agencies does that supplier work with?" with NO name at all -- correctly resolved to CACI via history, made a fresh real tool call, and returned the consistent real answer (3 agencies)
- [x] **AI Assistant page hardened**: `dashboard/pages/4_ai_assistant.py` now wraps `ask()` in try/except; a provider failure shows a clean error instead of a raw exception, the user's question stays in history, and no broken/empty assistant turn is ever persisted. **Verified live** by pointing a second preview instance at an unreachable Ollama URL (`OLLAMA_BASE_URL=http://localhost:1`, never touching the real service) and confirming: clean error shown, conversation preserved correctly across multiple failed turns and reruns, no stray empty bubbles
- [x] **Document Intelligence page hardened**: `dashboard/pages/3_document_intelligence.py`'s three DB-calling sections (search, document list, extracted facts) each wrapped in try/except with a clear `st.error` message; all prior behavior (supplier-scoped search, citations, excerpt display, empty-facts state) preserved unchanged
- [x] **MCP server fully protocol-hardened**: `mcp_server/server.py` now validates JSON-RPC structure and returns the correct error codes (-32700 parse error, -32600 invalid request, -32601 method not found, -32602 invalid params, -32603 internal error), implements the standard `ping` method, strictly distinguishes notifications (no `"id"` member -- never get a response) from requests (even `"id": null`), and logs exclusively to stderr via its own non-propagating logger so stdout carries only clean JSON-RPC. An unexpected tool/DB exception is caught and sanitized, never crashing the server
- [x] **Airflow DAG made portable**: removed the hardcoded `/Users/simrankhaira/...` path. Project root now resolves via `PROCURELENS_HOME` env var, falling back to deriving it from the DAG file's own location; task commands use the resolved venv's `python` directly (not `source activate`) with every path `shlex.quote()`-d. Documented the real constraint: a distributed Airflow executor needs the repo/venv/.env available on the worker, not just the scheduler. Airflow itself still NOT installed/run -- intentional, unchanged from the original Day 8 decision
- [x] **29 new tests** (254 -> 283): 2 for the fiscal-year chart semantics, 12 for assistant correctness/history/resilience (including 1 new real-Ollama test), 11 for MCP protocol hardening (10 subprocess + 1 direct unit test for the one exception path that can't be triggered through real tool arguments), 4 for Airflow portability — full counts and categories in the completion report below

### UI/UX redesign — presentation layer only, no backend/schema/metric changes
- [x] New `dashboard/components/` package: `formatting.py` (currency/number/percentage/HHI/date formatters, Decimal-aware), `theme.py` (light/dark CSS-variable tokens + injection + toggle, dark is default), `typography.py`, `navigation.py` (`st.page_link`-based sidebar, Streamlit's own auto-nav hidden via CSS), `layout.py` (`page_shell()`), `metrics.py` (KPI cards), `cards.py` (headers/callouts/methodology disclosure/empty-error-loading states), `badges.py` (concentration + fact-class pills), `charts.py` (Plotly horizontal bar charts, switched from an initial Altair pass per explicit request), `tables.py`, `insights.py` ("what stands out" sentence templates over caller-supplied, already-queried values — never computes its own stats)
- [x] All 5 pages redesigned to use the component library: `dashboard/app.py` (Home: KPI row, discovery cards, deterministic insights, methodology disclosure), `pages/1_executive_overview.py` (Market), `pages/2_supplier_intelligence.py` (tabbed Overview/Contracts/Financial Filings/Risk & Evidence, suggestion chips via `on_click` callback), `pages/3_document_intelligence.py`, `pages/4_ai_assistant.py` (suggested-prompt cards, same `on_click`-to-session_state pattern)
- [x] Real bugs found and fixed via live browser verification (not just unit tests): `st.dataframe(height=None)` invalid in this Streamlit version (`tables.py` now omits the kwarg when unset); `st.session_state[key] = value` after a widget with that key already rendered this run raises `StreamlitAPIException` — fixed by moving the write into a button `on_click` callback (runs before the widget is instantiated); `formatting._is_finite_number()` rejected `decimal.Decimal` (psycopg's native NUMERIC type), silently placeholdering every value from `get_supplier_contracts()` — fixed and regression-tested; dark theme initially left `st.chat_message()` bubbles and plain `st.button()` elements with Streamlit's default light-mode colors (invisible/low-contrast text) — fixed with explicit `stChatMessage`/`stButton` CSS overrides in `theme.py`
- [x] `requirements.txt`: added `plotly>=5.18` (charts), dropped the earlier `altair` pin (no longer imported anywhere)
- [x] New tests: `tests/test_dashboard_formatting.py` (37 cases incl. Decimal handling), `tests/test_dashboard_theme.py` (token selection + toggle); full suite **320/320 passing**, re-run after every change in this phase
- [x] Verified live in both themes via the browser preview: Home, Market, Suppliers (all 4 tabs), Documents (real semantic search), Assistant (real Ollama round-trip with tool calls + citations) — dataset-scope caveats, award-date chart title/caveat, and metric definitions all confirmed unchanged from pre-redesign behavior

### Public-release security, privacy & repository hardening pass
- [x] **Secrets audit**: scanned with `gitleaks` across full git history (`--log-opts="--all"`,
  all refs) and the working tree (including gitignored/untracked files). **No real secrets
  found.** The only credential-shaped strings anywhere are the placeholder values in
  `.env.example` and `docker-compose.yml`'s local dev defaults.
- [x] **`.gitignore` rewritten**: scoped `.env.*` + `!.env.example` negation (previously only
  `.env` was blocked), narrowly-scoped DB-dump patterns (`*.dump`, `*.sqlite*`, `*.db`,
  `pgdata/`) that deliberately avoid any blanket `*.sql` (which would've hidden the real tracked
  `db/schema.sql`), Streamlit's own local secrets/credentials files, IDE/OS/tool-local files.
  Verified via `git check-ignore -v` that `.env.example`/`db/schema.sql` stay tracked and `.env`
  is correctly ignored.
- [x] **`dashboard/db.py` connection-failure sanitization**: confirmed empirically (real bad-
  password connection attempt) that psycopg's `OperationalError` message includes host/user/
  port but not the password or full DSN — still a connection detail a public-facing page
  shouldn't surface, so the real exception is now logged locally only and a sanitized,
  actionable `RuntimeError` propagates to the UI instead. New tests:
  `tests/test_dashboard_db.py` (2 cases, monkeypatching `psycopg.connect`).
- [x] **Error-handling made consistent across all 5 dashboard pages** (previously only
  `3_document_intelligence.py` and `4_ai_assistant.py` had it): `dashboard/app.py` and
  `pages/1_executive_overview.py` and `pages/2_supplier_intelligence.py` now also catch
  unexpected exceptions, log the real detail to stderr only, and show a sanitized
  `error_state(...)` message instead of a raw traceback. `2_supplier_intelligence.py`'s four
  tabs were each extracted into a standalone render function so a failure in one tab can't take
  down the others. All three pages live-verified in-browser post-refactor (Home, Market
  Overview, Supplier Intelligence incl. the ambiguous-"CACI" and exact-match CACI, INC. -
  FEDERAL paths across Overview/Contracts tabs) with no new console or server errors.
- [x] **MCP server, connectors, config, and pipeline CLI scripts reviewed** — confirmed clean:
  no hardcoded secrets, stdout stays protocol-only on the MCP server, SEC EDGAR User-Agent
  handling doesn't log anything sensitive, `config/settings.py` fails fast with clear
  (non-leaking) errors.
- [x] **README rewritten for public-release accuracy** (was stale: claimed Ollama wasn't
  installed when it had been run live since Day 6, cited 283 tests, described only 4 dashboard
  pages). Added: an accurate `Environment variables` reference table, a `Dashboard` section
  (previously the whole UI/UX redesign had no README coverage at all), `Running the MCP server`
  and `Airflow integration` sections (previously missing entirely), a consolidated `Security
  and configuration` section, and a consolidated `Known limitations` section pulling together
  caveats that were previously scattered across the file.
- [x] **Global traceback suppression**: confirmed Streamlit 1.50's `client.showErrorDetails`
  defaults to `"full"` — any uncaught exception anywhere in the app renders a complete Python
  traceback (file paths, line numbers, raw exception text) directly in the browser, regardless
  of any page's own try/except. Added `.streamlit/config.toml` setting it to `"none"` as a
  global backstop. Also closed the two remaining unguarded `get_connection()` call sites
  (`pages/3_document_intelligence.py`, `pages/4_ai_assistant.py`) for defense in depth, matching
  the pattern already used on the other 3 pages. Live-verified all 5 pages still render
  correctly after the restart needed to pick up the new config.
- [x] **322/322 tests passing** (up from 320 — +2 for `dashboard/db.py`'s sanitization).

### Follow-up hardening pass (post-review)
- [x] **Fixed a stored-XSS vector**: `2_supplier_intelligence.py` interpolated a supplier's
  canonical name and UEI (database-derived, ultimately from USAspending's own free-text fields,
  never sanitized at ingestion) directly into raw HTML passed to `st.markdown(...,
  unsafe_allow_html=True)`. Extracted `escaped_identity_block()` into
  `dashboard/components/cards.py`, which `html.escape()`s both values before interpolation.
  6 new regression tests (`tests/test_dashboard_cards.py`) cover `<script>`, `<img onerror>`,
  `<svg onload>`, and combined payloads.
- [x] **Corrected `dashboard/db.py`'s docstring**: `st.cache_resource` is a process-wide
  singleton shared across ALL sessions, not "one connection per browser session" as previously
  (incorrectly) documented. Documented the real limitation — not safe for concurrent multi-user
  traffic without a connection pool — without changing the connection-handling code itself.
- [x] **Closed the last two unguarded `get_connection()` call sites**
  (`pages/1_executive_overview.py`, `pages/2_supplier_intelligence.py`) — now wrapped in the
  same sanitized error boundary as the other 3 pages.
- [x] **UX**: collapsed the supplier table on Market Overview into a "Show supplier table"
  expander under the chart, per feedback that the table duplicated the chart and read as
  overkill.
- [x] **328/328 tests passing** (up from 322 — +6 for the XSS regression tests).

## ⏳ Not done yet

### Day 10 — Docs, demo, decisions
- [ ] Screenshots, demo script, screen recording
- [ ] **Revisit hosting decision** (deferred earlier): Streamlit Community Cloud + Neon (free managed Postgres) + Claude for that instance only, vs. repo + recording only — Ollama can't run on free hosts either way
- [x] Final README pass — rewritten for accuracy, architecture diagrams added (`docs/architecture-{dark,light}.svg`)
- [x] Portfolio case study (`CASE_STUDY.md`) — problem, architecture, engineering retrospective, known limitations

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
pytest -q                                      # should show 328 passed
git log --oneline -10                          # recent history
```
