"""Canonical tool definitions, in Anthropic's native tool shape
(name/description/input_schema). ClaudeProvider passes these through
unchanged; OllamaProvider translates them to its own OpenAI-style
function-calling format internally (see service/llm_provider.py) -- the
rest of the app only ever sees this one shape.

Every tool is backed by a plain SQL query in service/queries.py, never an
LLM computing a number it could get wrong: the model picks which tool to
call and interprets the structured result, nothing more.
"""

from service import queries

TOOL_SCHEMAS = [
    {
        "name": "get_supplier_profile",
        "description": (
            "Look up a supplier's profile: canonical name, UEI, linked SEC CIKs, award count, "
            "and total potential/obligated contract value."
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
            "Aggregate federal contract spend (potential and obligated value) with optional filters "
            "by NAICS code, agency name, and US federal fiscal year."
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
        "description": "Rank suppliers by total obligated contract value, with optional NAICS/agency filters.",
        "input_schema": {
            "type": "object",
            "properties": {
                "naics_code": {"type": "string", "description": "6-digit NAICS code, e.g. 541512."},
                "agency_name": {"type": "string", "description": "Agency name or partial name."},
                "top_n": {"type": "integer", "description": "How many suppliers to return (default 5)."},
            },
            "required": [],
        },
    },
    {
        "name": "get_supplier_concentration",
        "description": (
            "Get the Herfindahl-Hirschman Index (HHI) supplier concentration for a NAICS code, "
            "on the standard 0-10000 scale."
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
                "top_k": {"type": "integer", "description": "How many excerpts to return (default 5)."},
            },
            "required": ["query"],
        },
    },
]

_TOOL_NAMES = {t["name"] for t in TOOL_SCHEMAS}


def call_tool(conn, name: str, arguments: dict) -> dict:
    """Routes a tool call by name to its backing implementation. Raises
    KeyError for an unknown tool name -- deciding how to surface that to
    the model/user is Day 6's assistant loop's job, not this dispatcher's."""
    if name == "get_supplier_profile":
        return queries.get_supplier_profile(conn, arguments["supplier_name"])
    if name == "get_contract_spend":
        return queries.get_contract_spend(
            conn,
            naics_code=arguments.get("naics_code"),
            agency_name=arguments.get("agency_name"),
            fiscal_year=arguments.get("fiscal_year"),
        )
    if name == "get_top_suppliers":
        return queries.get_top_suppliers(
            conn,
            naics_code=arguments.get("naics_code"),
            agency_name=arguments.get("agency_name"),
            top_n=arguments.get("top_n", 5),
        )
    if name == "get_supplier_concentration":
        return queries.get_supplier_concentration(conn, arguments["naics_code"])
    if name == "search_supplier_documents":
        return queries.search_supplier_documents(
            conn,
            query=arguments["query"],
            supplier_name=arguments.get("supplier_name"),
            top_k=arguments.get("top_k", 5),
        )
    raise KeyError(f"unknown tool: {name}")
