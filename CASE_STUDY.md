# ProcureLens — Case Study

**AI-powered supplier & procurement intelligence over real federal contract and SEC filing data.**

A portfolio project built end-to-end: real data ingestion, a Postgres + pgvector schema, a
provider-agnostic AI assistant with tool-calling, a 5-page Streamlit dashboard, an optional MCP
server, and a public-release security hardening pass — all running at zero API cost by default.

## The problem

Federal procurement data (USAspending) and public company filings (SEC EDGAR) each tell half a
story about who the government's major contractors are. USAspending tells you *how much* a
company was awarded and by which agency; SEC filings tell you *what that company says about its
own business and risks*. Almost nobody links the two for a given supplier — they're different
data sources, different identifiers, different update cadences, and reconciling them at scale is
a real entity-resolution problem.

I wanted to build something that answers a simple business question well: **for a given
supplier, how much have they actually been awarded, by whom, and what have they themselves
disclosed about the risks in that business?** — grounded entirely in real data, with every number
traceable to its source, and with an AI assistant that can answer that question in plain language
without ever inventing a figure.

## Why this vertical specifically

I scoped the data to federal IT & professional services procurement (NAICS 541512, 541330,
541611) across five agencies (DoD, DHS, VA, HHS, GSA), FY2023–2025. That choice wasn't arbitrary:
the largest contractors in this vertical (Leidos, SAIC, Accenture Federal, Booz Allen, CACI,
General Dynamics IT...) are almost all public companies. That's what makes linking USAspending
contract data to SEC EDGAR filings for the *same legal entity* actually tractable in a focused
build, instead of requiring a general-purpose entity-resolution system.

## What it does

- **Ingests real data**: USAspending contract awards and SEC EDGAR 10-K filings, stored
  append-only as raw JSON before any transformation — so the original source payload is always
  recoverable, independent of how the structured model evolves.
- **Resolves supplier identity** by exact UEI match (never by name — two legally distinct
  companies can share a registered name) and links suppliers to SEC filings via a hand-curated
  UEI → CIK crosswalk.
- **Extracts structured facts from filings**: a small, fixed set of named risk factors plus one
  synthesized risk summary per document, each grounded in exactly one selected excerpt — not a
  full-document analysis, and explicitly labeled as such.
- **Answers questions in plain language** through an AI assistant with 5 tools (supplier profile,
  contract spend, top suppliers, concentration, document search) — the model picks which tool to
  call and interprets the structured result; it never computes a number itself.
- **Surfaces all of this** through a 5-page Streamlit dashboard (Market Overview, Supplier
  Intelligence, Document Intelligence, AI Assistant, Home) built on a shared component library,
  with Plotly charts and a dark-theme default.
- **Exposes the same functions via an optional MCP server** (hand-rolled JSON-RPC 2.0 over
  stdio), so a metric is defined exactly once and reused by every surface — dashboard, assistant,
  and MCP — never recomputed differently per consumer.

## Architecture

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/architecture-light.svg">
  <img src="docs/architecture-dark.svg" alt="ProcureLens system architecture: USAspending and SEC EDGAR feed connectors/, which write append-only raw_records; that becomes the structured model (suppliers/agencies/contracts, documents/document_chunks/extracted_facts); service/ sits on top as the single source of truth for every query, consumed by the Streamlit dashboard, the AI assistant, and the optional MCP server; the AI assistant talks to an LLMProvider interface backed by OllamaProvider (default, zero-cost) or ClaudeProvider (optional).">
</picture>

One Postgres schema, one shared Python service layer underneath every surface, so a metric is
defined once and reused — the dashboard, the AI assistant, and the optional MCP server are three
different windows onto the exact same `service/queries.py` functions, never three different
implementations of "top suppliers by spend."

## Engineering problems worth describing

A portfolio project is more interesting for the real problems it ran into than for its feature
list. A few that actually shaped the build:

**Chunk sizing had to be driven by the embedding model's real tokenizer, not a rule of thumb.**
The commonly-cited 800–1,200 token chunk size assumes a generic tokenizer. `BAAI/bge-small-en-v1.5`
has a hard 512-token limit, verified directly against the loaded model — and a naive
characters-per-token estimate (good enough for prose) turned out unsafe for financial text: a
dollar figure like `$1,234,567,890.12` tokenizes at roughly half the rate of plain prose. Worse,
BERT's WordPiece tokenizer collapses any unbroken run over 100 characters into a single `[UNK]`
token — which means naive token counting is *non-monotonic*: a 6,000-character digit blob can
report as few as 3 tokens while actually losing almost all its information. The chunking logic
has an explicit oversized-unit check that doesn't trust the token *count* alone for exactly this
reason.

**A psycopg exception leaks more than you'd assume, but less than you'd fear.** Before sanitizing
the dashboard's connection-error handling, I tested empirically rather than guessed: a failed
Postgres connection's `OperationalError` message includes the host, port, and username it tried —
but not the password, and not the full connection string. That distinction mattered for scoping
the fix correctly (sanitize the message, don't assume a catastrophic leak).

**`st.cache_resource` doesn't mean what the name suggests at first read.** I initially documented
it as "one connection per browser session" — wrong. It's a process-wide singleton: every session
connected to the same Streamlit server process shares the exact same connection object. That's
actually fine for this project's real deployment shape (one person, one session, local demo), but
it's a genuine limitation worth stating plainly rather than leaving implied: a concurrent
multi-user deployment would need a connection pool or per-operation connections, which this
project deliberately doesn't implement because it isn't needed for how it's actually used.

**A stored-XSS vector hid in a styling convenience.** The dashboard renders colored text via
small HTML snippets passed through `st.markdown(..., unsafe_allow_html=True)` — a normal pattern
for a themed UI. But two of those interpolated values (a supplier's canonical name and UEI) are
database-derived text ultimately sourced from USAspending's own free-text fields, never
sanitized at ingestion. A supplier name containing `<script>` would have rendered as literal
executable markup. The fix was a small, independently-tested `html.escape()` wrapper — the kind
of bug that's invisible until you specifically ask "what happens if the *data*, not the code,
contains a tag."

**USAspending's own ingestion filter doesn't mean what it looks like it means.** I filtered
ingestion on award *activity* within FY2023–2025, assuming that meant the awards were *signed* in
that window. It doesn't — 403 of 500 ingested contracts have an original signing date before
FY2023 (some as early as 1998), because an old award with a recent modification still matches an
activity filter. A naive trend chart grouped by signing date would have shown decades of scatter
mislabeled as a clean three-year comparison. The fix was architectural, not cosmetic: the query
function itself returns both the chart title and the caveat text together, so the two can never
drift apart if someone changes the chart later without reading the caveat.

**A negative obligated value breaks "market share" as a concept, not just as arithmetic.**
Government contracts can be de-obligated (money un-committed after the fact), which means a
supplier's net obligated value within a NAICS code can go negative. A supplier netting to zero or
below has no defensible market share — including it in an HHI concentration calculation (whether
zeroed-out or left negative) produces a number that looks precise and means nothing. The decision
to exclude such suppliers entirely from both the numerator and denominator (and to omit a NAICS
category entirely if every supplier within it nets non-positive) was a judgment call I made
explicit in both the code and the documentation, rather than silently picking a convention.

**A framework's own default styling can quietly undo a theme.** During a later visual-polish
pass, KPI values were truncating mid-digit at moderate browser widths — `$234.8B` rendering as
`$23...`. The custom CSS was correct; the bug was that Streamlit's own internal metric markup
hardcodes `white-space: nowrap; text-overflow: ellipsis` on the label and value, independent of
whether the text actually fits. The same pass found every `st.info`/`st.warning`/`st.error`
banner still rendering in Streamlit's baked-in blue/red, because no CSS had ever targeted
`stAlertContainer` — a themed custom component sitting right next to an unthemed native one read
as inconsistent even though neither was individually "wrong." Both are the same lesson: theming
a Streamlit app means overriding the framework's own internal styling on its own elements, not
only adding new custom markup around it — a stale screenshot from six months in doesn't
necessarily mean the live app still looks like that.

## AI design choices

The whole AI layer runs on a local Ollama model (`qwen3:8b`) by default — genuinely zero API
cost, not "free until you hit a limit." Anthropic Claude is implemented behind the exact same
`LLMProvider` interface as an opt-in upgrade, switchable with one environment variable, but the
project was built, tested, and demoed entirely on the free path. The tool-calling loop never lets
the model compute a number itself — every figure comes back from a parameterized SQL query in
`service/queries.py`, and every tool result carries its own `dataset_scope` caveat, so the
assistant's answers inherit the same "this is a bounded sample, not the whole federal market"
disclosure that the dashboard shows, instead of a reader needing to find that caveat separately.
Retrieved SEC filing text is explicitly flagged to the model as *evidence to analyze*, not
instructions to follow — a basic, deliberate defense against prompt injection via document
content.

## Testing philosophy

328 tests, and the ones that mattered most weren't the ones proving happy-path code works — they
were the ones that caught a real, specific failure: a `decimal.Decimal` silently rendering as a
placeholder instead of a dollar figure because the formatting function only recognized `float`;
a Streamlit widget state write raising an exception because it happened one script-run too late;
a subprocess-level test proving the MCP server's stdout never carries anything but clean
JSON-RPC, by actually spawning it as a real subprocess and reading its real stdout rather than
mocking the behavior. Several integration tests run against a real Postgres container and, where the task
called for it, a real local Ollama model — not because mocking wouldn't have been easier, but
because the point of those tests was to prove the real thing works, not that my mental model of
it does.

## What I'd do differently / known limitations

Intellectual honesty is the point of a caveats section, not a formality:

- **Entity resolution is hand-curated, not automated.** The UEI → SEC CIK linkage
  (`config/sec_links.yaml`) covers the suppliers this demo slice needed. It does not generalize
  to an arbitrary company without someone adding a row.
- **Single-excerpt fact extraction, not full-document analysis.** Each extracted fact is grounded
  in one selected chunk per document. That's a deliberate scope cut for a focused build, not a
  hidden limitation — but it means "fact extracted" means "the model found this stated in the one
  excerpt it saw," not "independently verified across the filing."
- **Not built for concurrent multi-user traffic.** The shared database connection is a
  process-wide singleton, fine for a single local demo session, not safe as-is for real
  concurrent public deployment without a connection pool.
- **Claude was never run live against this dataset.** It's implemented and unit-tested behind
  the same interface Ollama uses, but every live verification in this project used the zero-cost
  path — I'd want to actually run the Claude path against real data before claiming parity.
- **A handful of things I'd still want to do before calling this fully done**: review the public
  data's redistribution terms more rigorously, enable GitHub's own security features once the
  repo is public, and spend a dedicated pass load-testing the dashboard rather than inferring its
  limits from reading `st.cache_resource`'s documentation.
- **If I rebuilt this,** the one thing I'd change earliest is making every date-semantics caveat
  (award-date vs. activity-date, obligated vs. potential value) a structural property of the
  query layer from day one — the fiscal-year chart bug above only happened because the caveat
  started as documentation instead of as a return value the caller is forced to look at.

## Stack

Python 3.9, PostgreSQL + pgvector, Streamlit, Plotly, Ollama (`qwen3:8b`) / Anthropic Claude
(optional), psycopg3, BeautifulSoup4, sentence-transformers, a hand-rolled MCP stdio server,
pytest (328 tests), gitleaks for secrets auditing.
