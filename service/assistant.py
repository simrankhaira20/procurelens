"""The AI business assistant: a bounded, provider-agnostic tool-calling
loop over service/tools.py. Works identically on Ollama (default,
zero-cost) or Claude (MODEL_PROVIDER=anthropic) -- it only ever calls
get_provider().generate(messages, tools) and reads back .text/.tool_calls,
never anything provider-specific.

Deliberately two rounds, not an open-ended agent loop:
  1. Ask with tools available. If the model answers in plain text with no
     tool calls, that's the final answer.
  2. If it requested one or more tools, execute them all (every number
     comes from service/queries.py's SQL, never the model), then make ONE
     more call with the results as context and tools=None, forcing a
     text-only synthesis. This bounds every question to at most 2 LLM
     calls -- no risk of an unbounded back-and-forth -- and sidesteps
     needing to replicate each provider's own multi-turn tool-result wire
     format (Anthropic's tool_use/tool_result content blocks vs Ollama's
     plain role="tool" messages), which the small LLMResponse/ToolCall
     abstraction deliberately doesn't carry.

This does mean a genuinely multi-step question ("look up supplier X, then
search its documents for Y") only gets one round of tool calls, not a
real multi-hop chase -- an accepted MVP limitation, not an oversight; the
5 tools here don't have strong interdependencies that need chaining.
"""

import json
import logging
from typing import Optional

from service.llm_provider import get_provider
from service.tools import TOOL_SCHEMAS, ToolArgumentError, call_tool

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a business intelligence assistant for ProcureLens, a federal \
procurement intelligence platform. Answer questions using the tools provided -- never \
compute or estimate a number yourself; every number must come from a tool result.

Rules:
- Use get_contract_spend, get_top_suppliers, or get_supplier_concentration for any \
numerical, ranking, or concentration question. Never estimate these yourself.
- Use search_supplier_documents for questions about a supplier's SEC filings, business \
risks, or business description, and cite the section_label and source_url you relied on.
- Use get_supplier_profile to resolve a supplier's identity, contract totals, and linked \
SEC CIKs.
- Every aggregate/ranking tool result includes a dataset_scope field describing the \
data's real scope (a bounded sample, not a comprehensive federal procurement database) \
-- reflect that caveat in your answer whenever you present a ranking or aggregate figure; \
never present it as if it covered the entire federal market.
- If a tool result includes a date_semantics_caveat or concentration_caveat, mention it.
- If a tool result shows found=False, an error, or an empty result, say so plainly -- do \
not guess, invent a number, or fabricate a citation.
- Keep answers concise and always say where a figure or claim came from.
"""

MAX_TOOL_RESULT_CHARS = 4000  # keep a single tool's result from flooding the synthesis prompt


def _summarize_tool_call(name: str, arguments: dict, result) -> str:
    serialized = json.dumps(result, default=str, indent=2)
    if len(serialized) > MAX_TOOL_RESULT_CHARS:
        serialized = serialized[:MAX_TOOL_RESULT_CHARS] + "\n... (truncated)"
    return f"Tool `{name}` called with arguments {arguments} returned:\n{serialized}"


def _execute_tool_calls(conn, tool_calls) -> dict:
    """Runs every requested tool call, never letting one failure abort the
    others. Returns {"executed": [...], "citations": [...], "summaries": [...]}."""
    executed = []
    citations = []
    summaries = []

    for tc in tool_calls:
        try:
            result = call_tool(conn, tc.name, tc.arguments)
        except (ToolArgumentError, KeyError) as exc:
            result = {"error": str(exc)}
            logger.warning("tool call %s(%r) failed validation/dispatch: %s", tc.name, tc.arguments, exc)

        executed.append({"name": tc.name, "arguments": tc.arguments, "result": result})
        summaries.append(_summarize_tool_call(tc.name, tc.arguments, result))

        if tc.name == "search_supplier_documents" and isinstance(result, dict):
            for r in result.get("results", []):
                citations.append(
                    {
                        "source_url": r.get("source_url"),
                        "section_label": r.get("section_label"),
                        "cik": r.get("cik"),
                        "similarity": r.get("similarity"),
                    }
                )

    return {"executed": executed, "citations": citations, "summaries": summaries}


def ask(question: str, conn, provider=None) -> dict:
    """Runs the bounded tool-calling loop for one question. Returns
    {"answer": str, "tool_calls": [...], "citations": [...]}.

    `provider` is injectable for tests (a fake with a .generate() method);
    defaults to the configured get_provider() for real use."""
    if not question or not question.strip():
        return {"answer": "Please ask a question.", "tool_calls": [], "citations": []}

    provider = provider or get_provider()
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question.strip()},
    ]

    first = provider.generate(messages, tools=TOOL_SCHEMAS)

    if not first.tool_calls:
        return {"answer": first.text, "tool_calls": [], "citations": []}

    outcome = _execute_tool_calls(conn, first.tool_calls)

    synthesis_prompt = (
        "Here are the results of the tool call(s) you requested:\n\n"
        + "\n\n".join(outcome["summaries"])
        + "\n\nUsing ONLY this information, write a concise answer to the original "
        "question above. Follow the system prompt's rules on caveats and citations."
    )
    messages.append({"role": "assistant", "content": first.text or "(requested tool call(s), no text yet)"})
    messages.append({"role": "user", "content": synthesis_prompt})

    final = provider.generate(messages, tools=None)
    answer = final.text or "I wasn't able to compose an answer from the tool results."

    return {"answer": answer, "tool_calls": outcome["executed"], "citations": outcome["citations"]}
