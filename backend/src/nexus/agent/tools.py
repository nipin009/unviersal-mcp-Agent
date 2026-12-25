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


def _text_enum(schema: dict[str, Any]) -> dict[str, Any]:
    """An enum of numbers or booleans (Swiggy's `vegFilter: {type: number, enum: [0, 1]}`):
    Gemini accepts only string enums and fails the whole request otherwise. Keep the type and
    move the allowed values into the description."""
    values = schema.get("enum")
    if not isinstance(values, list) or all(isinstance(v, str) for v in values):
        return schema
    out = {k: v for k, v in schema.items() if k != "enum"}
    allowed = ", ".join(str(v).lower() if isinstance(v, bool) else str(v) for v in values)
    desc = str(out.get("description", "")).rstrip()
    out["description"] = f"{desc} Allowed values: {allowed}.".strip()
    return out


def clean_schema(schema: Any) -> Any:
    if isinstance(schema, dict):
        schema = _text_enum(_collapse_nullable(schema))
        out = {k: clean_schema(v) for k, v in schema.items() if k not in _DROP_KEYS}
        if out.get("type") == "object" and "properties" not in out:
            out["properties"] = {}
        return out
    if isinstance(schema, list):
        return [clean_schema(v) for v in schema]
    return schema


def _required_choices(params: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Top-level `anyOf`/`oneOf` that only says which arguments must be given together
    (Swiggy: `anyOf: [{required: [addressId]}, {required: [latitude, longitude]}]`). Gemini's
    converter turns the parameters into a typeless union and the API rejects the request, so
    the rule moves into the tool description ("Give addressId, or latitude and longitude.")."""
    note = ""
    out = dict(params)
    for key in ("anyOf", "oneOf"):
        variants = out.get(key)
        if not isinstance(variants, list) or not variants:
            continue
        groups = [v.get("required") for v in variants if isinstance(v, dict)]
        if len(groups) != len(variants) or any(
            not isinstance(g, list) or set(v) != {"required"}
            for g, v in zip(groups, variants, strict=True)
        ):
            continue  # a real union of shapes: leave it
        del out[key]
        options = [" and ".join(str(a) for a in g) for g in groups if g]
        if options:
            word = "either" if key == "oneOf" else ""
            note += f" Give {word + ' ' if word else ''}{', or '.join(options)}."
    return out, note


def to_llm_tool(spec: ToolSpec) -> dict[str, Any]:
    params, required_note = _required_choices(clean_schema(spec.input_schema) or {})
    if params.get("type") != "object":
        params = {"type": "object", "properties": {}}
    # Full descriptions on purpose: shortening them (about 20% fewer prompt tokens) changed how
    # qwen3:8b approached SQL tasks (exploring schemas instead of following the server's
    # instructions), so the eval suite failed. Prompt caching recovers most of that cost.
    # The few with a `brief` in the YAML (long texts on running the server) are the exception.
    desc = spec.brief or spec.description
    if required_note:
        desc = desc[: MAX_DESCRIPTION - len(required_note) - 1].rstrip() + required_note
    if len(desc) > MAX_DESCRIPTION:
        desc = desc[: MAX_DESCRIPTION - 1] + "…"
    return {
        "type": "function",
        "function": {"name": spec.qualified_name, "description": desc, "parameters": params},
    }
