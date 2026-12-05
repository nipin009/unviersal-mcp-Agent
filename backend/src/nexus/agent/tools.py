"""Convert MCP tool specs into LLM tool definitions (OpenAI function format, which every
LangChain chat model accepts in `bind_tools`)."""

from __future__ import annotations

from typing import Any

from nexus.mcp.hub import ToolSpec

# JSON-schema keys some providers reject at the top level or anywhere (Gemini is strictest).
_DROP_KEYS = {"$schema", "$id", "examples"}
MAX_DESCRIPTION = 1024


def _collapse_nullable(schema: dict[str, Any]) -> dict[str, Any]:
    """`anyOf: [{X}, {type: null}]` -> `{X}`. Optionality is already expressed by `required`;
    small local models often mishandle anyOf and paste the schema in as the value."""
    for key in ("anyOf", "oneOf"):
        variants = schema.get(key)
        if isinstance(variants, list) and len(variants) == 2:
            non_null = [
                v for v in variants if not (isinstance(v, dict) and v.get("type") == "null")
            ]
            if len(non_null) == 1 and isinstance(non_null[0], dict):
                merged = {k: v for k, v in schema.items() if k != key}
                if merged.get("default", ...) is None:
                    merged.pop("default")
                return {**non_null[0], **merged}
    return schema


def clean_schema(schema: Any) -> Any:
    if isinstance(schema, dict):
        schema = _collapse_nullable(schema)
        out = {k: clean_schema(v) for k, v in schema.items() if k not in _DROP_KEYS}
        if out.get("type") == "object" and "properties" not in out:
            out["properties"] = {}
        return out
    if isinstance(schema, list):
        return [clean_schema(v) for v in schema]
    return schema


def to_llm_tool(spec: ToolSpec) -> dict[str, Any]:
    params = clean_schema(spec.input_schema) or {}
    if params.get("type") != "object":
        params = {"type": "object", "properties": {}}
    # Full descriptions on purpose: shortening them (about 20% fewer prompt tokens) changed how
    # qwen3:8b approached SQL tasks (exploring schemas instead of following the server's
    # instructions), so the eval suite failed. Prompt caching recovers most of that cost.
    desc = spec.description
    if len(desc) > MAX_DESCRIPTION:
        desc = desc[: MAX_DESCRIPTION - 1] + "…"
    return {
        "type": "function",
        "function": {"name": spec.qualified_name, "description": desc, "parameters": params},
    }
