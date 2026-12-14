# ProcureLens

**AI-powered supplier & procurement intelligence over real federal contract and SEC filing data.**

An AI-powered business intelligence platform over U.S. federal procurement data. It ingests
real contract award data (USAspending) and real public company filings (SEC EDGAR), resolves
supplier identity across both, and answers business questions with citation-backed answers over
a combination of SQL analytics and document retrieval (pgvector). The LLM behind those answers
is swappable — a local Ollama model by default, Anthropic Claude as an optional upgrade — so the
whole project runs and demos with zero API spend.

Portfolio project. Core build was a focused 8-10 day effort (hard cap 12 days), followed by a
UI/UX redesign pass, a public-release security/privacy hardening pass, and a later visual-polish
pass (gold/teal "city at night" palette, Fraunces + Inter typography, layout and theming fixes).
See "Status" below for exactly what's implemented, tested, or still to come — nothing in this
README describes functionality that hasn't actually been built and run.

**→ [Read the case study](CASE_STUDY.md)** for the engineering story behind this build: real
problems hit and how they were solved, AI/architecture design choices, and an honest
limitations section.

## Why this vertical

The demo data slice is federal IT & professional services procurement (NAICS 541512, 541330,
541611) across five agencies (DoD, DHS, VA, HHS, GSA), FY2023-2025. That vertical was chosen
deliberately: its largest contractors (Leidos, SAIC, Accenture Federal, Booz Allen, CACI, ...)
are almost all public companies, which is what makes linking USAspending contract data to SEC
EDGAR filings for the same supplier actually feasible in a focused build, without a general
entity-resolution system.

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/architecture-light.svg">
  <img src="docs/architecture-dark.svg" alt="ProcureLens system architecture: USAspending and SEC EDGAR feed connectors/, which write append-only raw_records; that becomes the structured model (suppliers/agencies/contracts, documents/document_chunks/extracted_facts); service/ sits on top as the single source of truth for every query, consumed by the Streamlit dashboard, the AI assistant, and the optional MCP server; the AI assistant talks to an LLMProvider interface backed by OllamaProvider (default, zero-cost) or ClaudeProvider (optional).">
</picture>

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
| 5 | Fact extraction + `LLMProvider` interface (Ollama + Claude) + tool definitions | ✅ run live against real Ollama (`qwen3:8b`) |
| 6 | AI assistant (provider-agnostic) + Executive Overview / Supplier Intelligence pages | ✅ |
| 7 | Document Intelligence / AI Assistant pages | ✅ |
| 8 | 🧩 MCP server (5 tools, real JSON-RPC over stdio) + Airflow DAG (code only, Airflow not installed) | ✅ |
| 9 | Testing & fixes, consolidated quality pass | ✅ 283/283 tests passing, all 4 dashboard pages + MCP server + a real-Ollama conversational follow-up live-verified |
| — | UI/UX redesign — component library, all 5 dashboard pages, Plotly charts, dark theme default | ✅ 320/320 tests passing, live-verified in both themes |
| — | Public-release security, privacy & repository hardening pass | ✅ secrets audit (gitleaks, none found), sanitized error handling on all 5 pages, `.gitignore` hardening, a fixed stored-XSS vector, docs accuracy pass, 328/328 tests passing |
| — | Visual-polish pass — gold/teal "city at night" palette + Fraunces/Inter typography, page-shell spacing fixes, Document Intelligence tabbed restructure, a standalone Project Report slide deck (`docs/ProcureLens_Project_Report.pdf`) | ✅ fixed a real Streamlit metric-truncation bug, themed `st.info`/`st.warning`/`st.error` to match the palette, fixed KPI-label terminology drift between pages; 325/328 tests passing (3 require a live Ollama model, excluded by default) |
| 10 | Screenshots, demo recording, final docs polish | ⏳ |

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
| Setup | Install [Ollama](https://ollama.com), pull a tool-capable model (this project was run and tested against `qwen3:8b`; `.env.example` defaults to `llama3.1:8b` as a generic placeholder — either works) | Set `ANTHROPIC_API_KEY` |
| Tool-calling | Supported by Ollama's `/api/chat` for tool-capable models; verified live — malformed/invalid arguments are caught and handled safely rather than crashing | Native, generally more reliable with multi-step tool chains |
| Answer quality | Verified live: tool-call results cross-checked digit-for-digit against direct `service/queries.py` calls (not hallucinated), correctly resolves pronouns/implicit subjects via conversational history, correctly carries dataset-scope caveats into its answers | Not run live in this project — Ollama has been the default throughout; Claude support is implemented and unit-tested behind the same interface, but its answer quality hasn't been exercised against this dataset |

`service/llm_provider.py` is unit-tested against mocked HTTP (Ollama) and a mocked Anthropic
client (Claude) — including a dedicated test (`test_ollama_provider_never_touches_anthropic`)
proving `ClaudeProvider` is never constructed when `MODEL_PROVIDER=ollama`, not merely unused.
Beyond that, real tool-calling quality has been verified live against a real local Ollama
model: `pipeline/fact_extraction.py` ran against all 11 real documents, the AI assistant
answered multi-turn questions (including follow-ups resolved only through conversation
history) with answers cross-checked against direct query results, and the dashboard's AI
Assistant page was verified against both a working and a deliberately-unreachable Ollama
endpoint. Claude (`anthropic`) is implemented and unit-tested but has not been run live against
this dataset — the project was built and demoed entirely on the zero-cost Ollama path. Switch
providers with one setting:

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
arguments)` validates arguments (non-blank required strings, correctly-typed optional filters,
`top_n`/`top_k` bounded to 1-50, rejecting bools-as-ints) *before* dispatching, then routes by
name; the Day 6 assistant loop and the optional Day 8 MCP server both call into these same
functions, so a metric can't silently diverge between surfaces. Arguments are model-generated
and therefore untrusted — `ToolArgumentError` is raised for anything invalid, and every query
in `service/queries.py` stays parameterized regardless (no argument is ever interpolated into
SQL text).

**Dataset-scope disclosure is in the tool results, not only this README.** `get_contract_spend`,
`get_top_suppliers`, `get_supplier_concentration`, and `get_supplier_profile` all return a
`dataset_scope` field stating plainly that the ingested data is a bounded sample, not a
comprehensive federal procurement database — so the Day 6 assistant sees this on every call,
not just a reader of this file. `get_contract_spend` additionally returns a
`date_semantics_caveat` whenever `fiscal_year` is used, since the filter runs on `award_date`
(original signing) while USAspending's own ingestion-time filter matched on award *activity*
— the two aren't the same thing, and the result says so rather than quietly conflating them.

`pipeline/fact_extraction.py` extracts a small, fixed set of facts per document — 2-4 named
risk factors (`fact_class='extracted_fact'`, literally stated in the source excerpt) plus one
synthesized risk summary (`fact_class='model_interpretation'`) — via `get_provider()`, so it
runs on Ollama at zero cost by default. No confidence score is stored: neither provider gives
a calibrated signal in this MVP, and fabricating one would break the same "don't invent
numbers" rule the rest of this project follows. Every fact keeps its source `chunk_id`, and
`service/queries.get_extracted_facts_for_document()` joins that back to the chunk's
`section_label`/`chunk_text` for Day 6's dashboard to display as evidence — but each fact is
grounded in exactly ONE selected excerpt per document (`pick_source_chunk`), not a
full-document analysis; `fact_class='extracted_fact'` means the model found that risk factor
named in the excerpt it was shown, not that it's independently verified.

## Dashboard

Five Streamlit pages, all built on a shared `dashboard/components/` library (formatting,
theming, typography, navigation, layout, KPI cards, badges, charts, tables, insight text) so
visual language and number formatting are defined once, not reimplemented per page:

- **Home** (`dashboard/app.py`) — top-line KPIs, navigation into the other pages, deterministic
  "what stands out" insights computed from the same `service/queries.py` functions every other
  page uses.
- **Market Overview** (`pages/1_executive_overview.py`) — spend totals, top suppliers, HHI
  concentration, and the award-date trend chart.
- **Supplier Intelligence** (`pages/2_supplier_intelligence.py`) — search a supplier by name,
  tabbed Overview / Contracts / Financial Filings / Risk & Evidence view.
- **Document Intelligence** (`pages/3_document_intelligence.py`) — two tabs: semantic search over
  SEC filing text, and an extracted-facts inspector per document.
- **AI Business Assistant** (`pages/4_ai_assistant.py`) — chat UI over the tool-calling loop,
  showing which provider/model answered and which tools it called.

Visual language is a dark, editorial "city at night" palette — gold primary accent, teal
secondary accent, Fraunces for headings/KPI values paired with Inter for body text — applied
through CSS variables injected once in `dashboard/components/theme.py`, including Streamlit's
own native alert/metric styling (not just custom markup), so the whole app reads as one
consistent surface rather than themed custom components next to unthemed default ones. Charts
are Plotly (horizontal bar charts, themed to match light/dark mode); the theme defaults to dark
and is user-togglable per session via `st.session_state`. Every number shown goes through
`dashboard/components/formatting.py`, which handles `decimal.Decimal` (psycopg's native type for
Postgres `NUMERIC` columns) correctly rather than rendering a placeholder. Run it with:

```bash
streamlit run dashboard/app.py
```

**[`docs/ProcureLens_Project_Report.pdf`](docs/ProcureLens_Project_Report.pdf)** is a standalone,
8-slide companion deck (problem, architecture, data flow, stack, engineering decisions, testing,
limitations) — built to tab over to during a screen recording rather than living as another
dashboard page, and short enough that each slide reads in the time it's on screen.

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

### Environment variables

All of these live in `.env` (copied from `.env.example`, never committed — see
`.gitignore`). None of the values in `.env.example` are real credentials; they're the same
trivial local-dev defaults `docker-compose.yml` already falls back to.

| Variable | Required | Purpose |
|---|---|---|
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` / `POSTGRES_PORT` | Yes | Local Postgres container credentials — only reachable from `localhost`, not a deployed secret |
| `DATABASE_URL` | Yes | Full connection string the Python app uses; must match the Postgres settings above |
| `MODEL_PROVIDER` | Yes | `ollama` (default, zero-cost) or `anthropic` |
| `OLLAMA_BASE_URL` / `OLLAMA_MODEL` | Only if `MODEL_PROVIDER=ollama` | Where Ollama is running and which pulled model to call |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL` | Only if `MODEL_PROVIDER=anthropic` | Leave blank to stay on Ollama; never commit a real key |
| `SEC_EDGAR_USER_AGENT` | Yes (for ingestion) | SEC EDGAR requires a descriptive, identifying User-Agent or it returns HTTP 403 — use your own contact info, not a placeholder, if you run real ingestion |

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

### Running the MCP server (optional)

`mcp_server/server.py` is a hand-rolled MCP server speaking real JSON-RPC 2.0 over stdio — the
official `mcp` Python SDK requires Python ≥3.10, and this project is 3.9 throughout, so the
(simple, well-documented) wire protocol is implemented directly instead. It exposes the same 5
tools (`service/tools.py`) the AI assistant uses, so a metric can't diverge between surfaces.
Run it as a subprocess driven by an MCP-compatible client, or exercise it directly:

```bash
python -m mcp_server.server
```

It reads one newline-delimited JSON-RPC message per line from stdin and writes responses to
stdout; all logging goes to stderr only, so stdout never carries anything but the protocol
(`tests/test_mcp_server.py` spawns it as a real subprocess and verifies this). There is no
authentication layer — this is a local development tool, not something to expose on a network
port.

### Airflow integration (code only — not installed or run)

`airflow/dags/procurelens_pipeline.py` wraps the 4 `pipeline/run_*.py` CLI scripts in
dependency order. **Airflow itself is not installed anywhere in this project** — that was a
deliberate scope decision (a heavy, version-pinned install wasn't worth it for one optional
item). The DAG is verified by `tests/test_airflow_dag.py` via AST-based structural checks
(syntax validity, expected task ids, dependency chain, every referenced `pipeline.*` module
actually existing) — this proves the file is structurally sound, not that a running Airflow
scheduler has ever actually executed it. The project root resolves via the
`PROCURELENS_HOME` environment variable if set, falling back to deriving it from the DAG
file's own location — never a hardcoded path — and task commands invoke the resolved venv's
`python` directly. A distributed Airflow executor would need the repo, its venv, and `.env` available on
the worker, not just the scheduler — this is documented in the DAG file but not solved here.

## Document pipeline (Day 4)

`pipeline/text_extraction.py` strips SEC EDGAR's inline-XBRL HTML down to clean text —
confirmed by inspecting real stored payloads that narrative text is interleaved with hidden
`<... style="display:none">` XBRL metadata, which is explicitly stripped rather than left for
BeautifulSoup's default `get_text()` to garble into the output.

`pipeline/chunking.py` splits on the document's own Item headings ("Item 1. Business", "Item
1A. Risk Factors", ...) as the real section boundaries, then further splits an oversized
section by paragraph with modest overlap. **Chunk size deviates from the commonly-cited
800-1,200 token guidance on purpose**: `BAAI/bge-small-en-v1.5` has a hard 512-token
`max_seq_length`, verified directly against the loaded model. Sizing is by **exact token
count** (the model's own tokenizer, including `[CLS]`/`[SEP]`), not character count — an
initial char-based estimate (~5.3 chars/token for plain prose) turned out unsafe for
financial text: a real dollar figure like `$1,234,567,890.12` tokenizes at ~2.4 chars/token,
less than half the prose estimate. Chunk bodies target 400 tokens (hard ceiling 460), leaving
40 tokens of reserved headroom for the section heading `build_passage_input` prepends at embed
time (see below) — verified against every real heading in the corpus (longest costs ~27
tokens) that body + heading always lands under 512.

Oversized paragraphs fall back through sentence boundaries, then word boundaries, then a hard
character cut — and that fallback chain had to account for a real tokenizer quirk, not just
length: BERT's WordPiece has `max_input_chars_per_word=100`, so an unbroken run (no whitespace)
past 100 characters collapses to a single `[UNK]` token. That makes naive token counting
*non-monotonic* — a 6,000-character digit blob reports just 3 tokens, deceptively "fitting" a
440-token budget while actually losing almost all its information to one `[UNK]`. The
oversized-unit check (`_is_oversized_unit`) treats any unbroken run over 80 characters as
needing a hard split regardless of what `count_tokens` reports, while leaving normal
multi-word sentences (which can be far longer than 80 characters and still perfectly safe) to
pack efficiently as before.

**Overlap and separator fidelity, fixed in a follow-up pass**: the fallback chain above
originally dropped overlap once it recursed past the paragraph level, and reassembled
sentence/word pieces with a fixed `" "` joiner — silently normalizing whatever whitespace
(a tab, a double space) actually separated them in the source. Both are fixed: every fallback
level (sentence, word, *and* hard-character) now carries a modest overlap into the next piece
— the hard-character level clamps its overlap to a quarter of `MAX_SAFE_WORD_CHARS` specifically
because a full-sized overlap carried into an already-tight 80-char piece would leave little or
no room for new content, risking near-zero forward progress (a regression test pins exactly
that). Sentence/word splitting now captures the real separator with the split regex and keeps
it attached to its unit, so concatenating pieces with `overlap_chars=0` reproduces the source
byte-for-byte, tabs and double spaces included — a claim the previous docstring made without
actually being true once a separator wasn't a plain single space.

**The 40-token label reserve is a design-time budget, not the last line of defense.**
`pipeline/documents.py`'s `_safe_passage_input()` re-validates `build_passage_input`'s actual
output against the model's real `MAX_SEQ_TOKENS` before every embed call. If some future
section heading is long enough to blow even that reserve, it falls back to the body alone
(which chunking.py's own `HARD_MAX_TOKENS` already guarantees fits) rather than silently
truncating anything — and if the body alone is somehow still oversized, that means chunking's
own guarantee was violated, which raises loudly instead of being papered over.

`pipeline/embeddings.py` wraps `sentence-transformers` for `BAAI/bge-small-en-v1.5` — 384-dim,
L2-normalized vectors, loaded once per process. `build_passage_input()` embeds each chunk as
**section heading + body** (skipping the prepend if the body already starts with the heading)
so the vector reflects topic context the body text alone might not restate — proven in
`tests/test_embeddings.py` with a generic sentence that measurably ranks differently depending
on which heading it's embedded under. The stored/displayed `chunk_text` is never altered by
this; only the string handed to the model differs. Queries still get bge's recommended
retrieval instruction prefix, unchanged from Day 4.

`pipeline/retrieval.py` does pgvector cosine-distance search over `document_chunks`, with an
optional `supplier_id` filter resolved through `supplier_external_links.cik` — the same join as
`pipeline/document_queries.py` — so it works correctly even for a CIK shared by two suppliers
(General Dynamics Information Technology and Electric Boat Corporation both correctly surface
the same GD 10-K).

## Security and configuration

- **Never commit a real `.env`.** `.gitignore` blocks `.env` and any `.env.*` variant except
  `.env.example` (which contains only placeholder/local-dev values, never a real credential).
  It also blocks local database dumps (`*.dump`, `*.sqlite*`, `*.db`, `pgdata/`), logs, and
  Streamlit's own local secrets/credentials files.
- **Secrets audit**: this repository was scanned with [gitleaks](https://github.com/gitleaks/gitleaks)
  across both the full git history (`--log-opts="--all"`) and the working tree, including
  gitignored/untracked files. No real secrets were found. The only Postgres/API-key-shaped
  strings present anywhere are the placeholder values in `.env.example` and
  `docker-compose.yml`'s local dev defaults.
- **Error handling is sanitized for public use.** Every dashboard page catches unexpected
  exceptions, logs the real detail locally (stderr) for debugging, and shows the user a generic
  message — no stack trace, SQL, file path, or database connection detail (host/user/port) is
  ever rendered in the UI. The AI assistant sanitizes tool-execution errors the same way before
  they reach the model. `.streamlit/config.toml` also sets `client.showErrorDetails = "none"` —
  Streamlit's own default (`"full"`) would otherwise render a complete traceback for *any*
  uncaught exception, independent of each page's try/except handling.
- **SEC filing text passed to the LLM is treated as untrusted evidence, not instructions** — an
  explicit system-prompt instruction defends against basic prompt injection via retrieved
  document text.
- **Database-derived text is HTML-escaped before display.** The Supplier Intelligence page
  renders a supplier's canonical name and UEI (both ultimately sourced from USAspending's own
  free-text fields, never sanitized at ingestion) through `dashboard/components/cards.py`'s
  `escaped_identity_block()`, which escapes both values before interpolating them into HTML —
  a value containing markup renders as literal text, never executes. Regression-tested in
  `tests/test_dashboard_cards.py`.
- **If you fork or extend this project**: rotate any credential before reusing it in a context
  beyond local development, and don't reuse the `.env.example` Postgres password anywhere real
  — it's a placeholder, not a secret, but it's also not meant for production use as-is.

## Known limitations

- **Bounded sample, not a comprehensive database.** The ingested data covers 3 NAICS codes
  (541512, 541330, 541611), 5 federal agencies, capped at roughly the top 100 awards by value
  per agency (~500 contracts total, ~185 suppliers, 11 SEC filings). Every tool result and
  dashboard page states this via `dataset_scope`/methodology disclosures — it is not a
  comprehensive ranking of federal procurement.
- **USAspending's ingestion filter matches award *activity*, not original signing date.** 403
  of 500 ingested contracts have an original `award_date` before FY2023 (some as early as
  1998) because an old award with a recent modification still matched the filter. Trend charts
  are explicitly bounded to FY2023+ and labeled by original award-date, not procurement
  activity — see "Metric definitions" above.
- **`potential_value` (ceiling) and `obligated_value` (committed-to-date) are never revenue.**
  Neither is cash received or recognized by the supplier. 5 of 500 contracts have
  `obligated_value` > `potential_value` — a real upstream USAspending data quality issue,
  preserved as-is rather than "corrected."
- **UEI → SEC CIK linkage is hand-curated** (`config/sec_links.yaml`), not an automated
  entity-resolution system. It covers the suppliers this demo slice needed and does not
  generalize to arbitrary companies.
- **Fact extraction is single-excerpt, not full-document analysis.** `pick_source_chunk` picks
  one chunk per document (risk-labeled preferred, else longest); a listed fact means the model
  found that item named in that excerpt, not that it has been independently verified. No
  confidence score is stored — neither provider gives a calibrated signal in this MVP.
- **Supplier identity is resolved by exact UEI match only.** Two legally-identical names with
  different UEIs are never merged (e.g. two distinct "BOOZ ALLEN HAMILTON INC" rows).
- **HHI concentration excludes de-obligated (net ≤ 0) suppliers** from both numerator and
  denominator; a NAICS where every supplier nets ≤ 0 is omitted entirely rather than emitting a
  misleading value.
- **Airflow is not installed or run anywhere in this project** — the DAG is code-reviewed and
  structurally tested (AST-based), never executed by a real scheduler. See "Airflow
  integration" above.
- **Claude (`anthropic` provider) has not been run live against this dataset.** It's
  implemented and unit-tested behind the same `LLMProvider` interface Ollama uses, but all live
  verification in this project used the zero-cost Ollama path.
- **No SAM.gov connector, no PDF/OCR ingestion, no full obligation-modification history.** Out
  of scope for this MVP by design, not a bug.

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
dashboard/                Streamlit app (5 pages: Home, Market Overview, Supplier Intelligence,
                         Document Intelligence, AI Business Assistant) + components/ (shared
                         formatting, theming, layout, charts, tables, cards, badges, insights)
mcp_server/                (optional) hand-rolled MCP stdio server, all 5 service/tools.py
                         tools, real JSON-RPC 2.0 (official `mcp` SDK needs Python >=3.10;
                         this project is 3.9 throughout, see mcp_server/server.py)
airflow/dags/                (optional) one DAG wrapping the pipeline/ CLI scripts --
                         code only, Airflow itself isn't installed (see that file's docstring)
docs/                        architecture-{dark,light}.svg (this README's diagram) and
                         ProcureLens_Project_Report.pdf (standalone screen-recording deck)
tests/                     328 tests covering connectors, pipeline, service layer, dashboard
                         components, MCP server (real subprocess), and Airflow DAG structure
```

## Example business questions (target — being validated as pages ship)

- Which suppliers are receiving the highest contract award value in federal IT services?
- How concentrated is spend across suppliers in this slice (HHI)?
- Which agencies are increasing award activity year over year?
- What do a supplier's SEC filings say about the business line matching their federal work?
