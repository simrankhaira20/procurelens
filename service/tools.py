"""Canonical tool definitions, in Anthropic's native tool shape
(name/description/input_schema). ClaudeProvider passes these through
unchanged; OllamaProvider translates them to its own OpenAI-style
function-calling format internally (see service/llm_provider.py) -- the
rest of the app only ever sees this one shape.

Every tool is backed by a plain SQL query in service/queries.py, never an
LLM computing a number it could get wrong: the model picks which tool to
call and interprets the structured result, nothing more.

call_tool() validates arguments BEFORE dispatching to SQL. Tool arguments
come from a model's output, which can be malformed, blank, wrong-typed, or
carry an unreasonable limit -- none of that is ever interpolated into SQL
(every query in service/queries.py stays parameterized); invalid
arguments raise ToolArgumentError here, before a query is even built.
"""

from typing import Optional

from service import queries

MAX_RESULT_LIMIT = 50  # sensible ceiling for top_n/top_k -- nobody needs a ranked list beyond this

TOOL_SCHEMAS = [
    {
        "name": "get_supplier_profile",
        "description": (
            "Look up a supplier's profile within the ingested sample: canonical name, UEI, "
            "linked SEC CIKs, award count, and total potential/obligated contract value. "
            "Covers a bounded dataset, not all federal suppliers."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "supplier_name": {"type": "string", "description": "Supplier name or partial name to search for."},
            },
            "required": ["supplier_name"],
        },
    },
    {
        "name": "get_contract_spend",
        "description": (
            "Aggregate federal contract spend (potential and obligated value) within the ingested "
            "sample, with optional filters by NAICS code, agency name, and US federal fiscal year. "
            "Not a comprehensive federal spend total -- see the result's dataset_scope field."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "naics_code": {"type": "string", "description": "6-digit NAICS code, e.g. 541512."},
                "agency_name": {"type": "string", "description": "Agency name or partial name, e.g. 'Department of Defense'."},
                "fiscal_year": {"type": "integer", "description": "US federal fiscal year, e.g. 2024 (Oct 2023-Sep 2024)."},
            },
            "required": [],
        },
    },
    {
        "name": "get_top_suppliers",
        "description": (
            "Rank suppliers by total obligated contract value WITHIN THE INGESTED SAMPLE, with "
            "optional NAICS/agency filters. Not a comprehensive ranking of federal contractors."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "naics_code": {"type": "string", "description": "6-digit NAICS code, e.g. 541512."},
                "agency_name": {"type": "string", "description": "Agency name or partial name."},
                "top_n": {"type": "integer", "description": f"How many suppliers to return (default 5, max {MAX_RESULT_LIMIT})."},
            },
            "required": [],
        },
    },
    {
        "name": "get_supplier_concentration",
        "description": (
            "Get the Herfindahl-Hirschman Index (HHI) supplier concentration for a NAICS code, "
            "on the standard 0-10000 scale, computed over the bounded ingested sample for that "
            "code -- not the entire federal market for it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "naics_code": {"type": "string", "description": "6-digit NAICS code, e.g. 541512."},
            },
            "required": ["naics_code"],
        },
    },
    {
        "name": "search_supplier_documents",
        "description": (
            "Semantic search over suppliers' SEC 10-K filing text. Returns the most relevant excerpts "
            "with source citations (document, section, similarity score). Optionally scoped to one supplier."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural-language search query."},
                "supplier_name": {"type": "string", "description": "Optional: restrict results to this supplier's filings."},
                "top_k": {"type": "integer", "description": f"How many excerpts to return (default 5, max {MAX_RESULT_LIMIT})."},
            },
            "required": ["query"],
        },
    },
]

_TOOL_NAMES = {t["name"] for t in TOOL_SCHEMAS}


class ToolArgumentError(Exception):
    """Raised when a tool call's arguments fail validation. Caught by the
    Day 6 assistant loop and surfaced to the model/user as an error
    result -- never passed through to a SQL query."""


def _require_string(arguments: dict, field: str) -> str:
    value = arguments.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ToolArgumentError(f"'{field}' is required and must be a non-empty string, got {value!r}")
    return value.strip()


def _optional_string(arguments: dict, field: str) -> Optional[str]:
    value = arguments.get(field)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ToolArgumentError(f"'{field}' must be a non-empty string if provided, got {value!r}")
    return value.strip()


def _optional_int(arguments: dict, field: str, minimum: int, maximum: int) -> Optional[int]:
    value = arguments.get(field)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolArgumentError(f"'{field}' must be an integer, got {value!r}")
    if value < minimum or value > maximum:
        raise ToolArgumentError(f"'{field}' must be between {minimum} and {maximum}, got {value}")
    return value


def call_tool(conn, name: str, arguments: dict) -> dict:
    """Validates, then routes a tool call by name to its backing
    implementation. Raises ToolArgumentError for invalid arguments, or
    KeyError for an unrecognized tool name -- deciding how to surface
    either to the model/user is Day 6's assistant loop's job, not this
    dispatcher's."""
    if name not in _TOOL_NAMES:
        raise KeyError(f"unknown tool: {name}")
    if not isinstance(arguments, dict):
        raise ToolArgumentError(f"tool arguments must be an object, got {type(arguments).__name__}")

    if name == "get_supplier_profile":
        supplier_name = _require_string(arguments, "supplier_name")
        return queries.get_supplier_profile(conn, supplier_name)

    if name == "get_contract_spend":
        naics_code = _optional_string(arguments, "naics_code")
        agency_name = _optional_string(arguments, "agency_name")
        fiscal_year = _optional_int(arguments, "fiscal_year", minimum=2000, maximum=2100)
        return queries.get_contract_spend(conn, naics_code=naics_code, agency_name=agency_name, fiscal_year=fiscal_year)

    if name == "get_top_suppliers":
        naics_code = _optional_string(arguments, "naics_code")
        agency_name = _optional_string(arguments, "agency_name")
        top_n = _optional_int(arguments, "top_n", minimum=1, maximum=MAX_RESULT_LIMIT)
        return queries.get_top_suppliers(conn, naics_code=naics_code, agency_name=agency_name, top_n=top_n or 5)

    if name == "get_supplier_concentration":
        naics_code = _require_string(arguments, "naics_code")
        return queries.get_supplier_concentration(conn, naics_code)

    if name == "search_supplier_documents":
        query = _require_string(arguments, "query")
        supplier_name = _optional_string(arguments, "supplier_name")
        top_k = _optional_int(arguments, "top_k", minimum=1, maximum=MAX_RESULT_LIMIT)
        return queries.search_supplier_documents(conn, query=query, supplier_name=supplier_name, top_k=top_k or 5)

    raise KeyError(f"unknown tool: {name}")  # unreachable given the _TOOL_NAMES check above
