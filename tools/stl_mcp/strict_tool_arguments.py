"""Candidate-side argument guards for the MCP boundary.

The installed MCP SDK deliberately pre-parses JSON-looking strings because some
clients send arrays and objects as strings.  That is useful for a general
server, but unsafe for this curation candidate: a malformed academic payload
must be rejected at the boundary instead of repaired or wrapped.  This module
keeps the guard local to the candidate server and does not change the installed
Hermes or MCP packages.
"""

from __future__ import annotations

from functools import lru_cache
import json
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import ValidationError
from mcp.server.mcpserver.utilities.func_metadata import FuncMetadata


class DuplicateJSONKeyError(ValueError):
    """Raised when a JSON object contains a key more than once."""


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateJSONKeyError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def strict_json_loads(raw: bytes | str) -> Any:
    """Decode JSON without duplicate keys or non-finite numeric constants."""

    def reject_constant(value: str) -> Any:
        raise ValueError(f"non-finite JSON constant: {value}")

    return json.loads(
        raw,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=reject_constant,
    )


@lru_cache(maxsize=64)
def _validator(arg_model: type[Any]) -> Draft202012Validator:
    return Draft202012Validator(arg_model.model_json_schema())


def _safe_input(value: Any) -> str:
    """Avoid echoing source text or academic payloads in validation errors."""

    if value is None:
        return "<null>"
    return f"<{type(value).__name__}>"


def _pydantic_error(path: tuple[Any, ...], message: str, value: Any) -> ValidationError:
    # Pydantic's Tool wrapper turns ValidationError into a model-visible ToolError.
    # Keep the input marker type-only so error feedback cannot rewrite or repeat
    # source prose, identifiers, or other curation content.
    return ValidationError.from_exception_data(
        "Tool arguments",
        [
            {
                "type": "value_error",
                "loc": path or ("arguments",),
                "msg": f"Value error, {message}",
                "input": _safe_input(value),
                "ctx": {"error": message},
            }
        ],
    )


def _prepare_shape_error(data: dict[str, Any]) -> tuple[tuple[Any, ...], str] | None:
    """Keep the shallow prepare schema strict without a large union schema."""
    operations = data.get("operations")
    requirements = data.get("requirements")
    if isinstance(operations, dict):
        operations = [operations]
    if not isinstance(operations, list) or not isinstance(requirements, list):
        return None  # Draft JSON Schema reports the native container error.
    for index, operation in enumerate(operations):
        path = ("operations", index)
        if not isinstance(operation, dict):
            return path, "each operation must be a native JSON object"
        if "target_id" in operation and operation["target_id"] is None:
            return path + ("target_id",), "target_id must be omitted or a native string/object"
        if operation.get("kind") != "knowledge_draft":
            continue
        required = {"key", "kind", "schema_version", "work_id", "expected_version", "data"}
        missing = required - set(operation)
        if missing:
            return path, "knowledge_draft is missing required fields"
        draft = operation.get("data")
        if not isinstance(draft, dict):
            return path + ("data",), "knowledge_draft.data must be a native JSON object"
        if not {"document_revision_id", "proposals", "provenance"} <= set(draft):
            return path + ("data",), "knowledge_draft.data requires document_revision_id, proposals and provenance"
        proposals = draft.get("proposals")
        if not isinstance(proposals, list):
            return path + ("data", "proposals"), "proposals must be a native JSON array"
        for proposal_index, proposal in enumerate(proposals):
            proposal_path = path + ("data", "proposals", proposal_index)
            if not isinstance(proposal, dict) or not {"id", "kind", "payload"} <= set(proposal):
                return proposal_path, "each proposal requires id, kind and payload"
            if "dependencies" in proposal and (
                not isinstance(proposal["dependencies"], list)
                or any(not isinstance(value, str) for value in proposal["dependencies"])
            ):
                return proposal_path + ("dependencies",), "dependencies must be a native string array"
            payload = proposal.get("payload")
            if not isinstance(payload, dict):
                return proposal_path + ("payload",), "proposal.payload must be a native JSON object"
            if proposal.get("kind") == "assertion":
                assertion_fields = {"text", "predicate", "expression", "category", "direction", "conditions", "participants", "evidence", "social_context"}
                if not assertion_fields <= set(payload):
                    return proposal_path + ("payload",), "assertion payload is incomplete"
                if not isinstance(payload.get("evidence"), list) or not isinstance(payload.get("participants"), list):
                    return proposal_path + ("payload",), "assertion evidence and participants must be native arrays"
            if proposal.get("kind") == "wiki_patch":
                if not {"operation", "work_id", "block_id", "block"} <= set(payload):
                    return proposal_path + ("payload",), "wiki_patch payload is incomplete"
                block = payload.get("block")
                if not isinstance(block, dict) or not isinstance(block.get("text"), str) or not isinstance(block.get("references"), list):
                    return proposal_path + ("payload", "block"), "wiki_patch.block requires native text and references"
    for index, requirement in enumerate(requirements):
        path = ("requirements", index)
        if not isinstance(requirement, dict) or not {"section", "state", "reason"} <= set(requirement):
            return path, "each requirement requires section, state and reason"
        if not all(isinstance(requirement[key], str) for key in ("section", "state", "reason")):
            return path, "requirement fields must be strings"
    return None


class StrictFuncMetadata(FuncMetadata):
    """MCP metadata that validates native JSON types before SDK coercion."""

    tool_name: str = ""

    def pre_parse_json(self, data: dict[str, Any]) -> dict[str, Any]:
        # Hermes' custom-provider bridge hands the standard JSON-RPC
        # ``arguments`` object to the SDK as its JSON text.  Decode that
        # outer envelope once, while keeping all nested values native.  This
        # preserves the boundary against the dangerous case where a caller
        # puts ``operations`` or ``requirements`` themselves in strings.
        if isinstance(data, str):
            try:
                data = strict_json_loads(data)
            except (TypeError, ValueError, json.JSONDecodeError):
                raise _pydantic_error((), "arguments must be a JSON object", data)
        if not isinstance(data, dict):
            raise _pydantic_error((), "arguments must be a JSON object", data)

        validator = _validator(self.arg_model)
        error = next(validator.iter_errors(data), None)
        if error is not None:
            path = tuple(error.absolute_path)
            # JSON Schema already distinguishes array/object/string/number and
            # required fields.  Do not call the SDK's repair parser after this.
            raise _pydantic_error(
                path,
                "native JSON types are required; arrays and objects must not be JSON-encoded strings",
                data,
            )

        if self.tool_name == "stl_prepare_changes":
            shape_error = _prepare_shape_error(data)
            if shape_error is not None:
                path, message = shape_error
                raise _pydantic_error(path, message, data)

        # Returning a shallow copy preserves every nested value and prevents the
        # SDK's permissive string-to-container conversion from running.
        return dict(data)


def install_strict_argument_validation(server: Any) -> None:
    """Replace each registered tool's metadata with the strict local variant."""

    manager = getattr(server, "_tool_manager", None)
    tools = getattr(manager, "_tools", None)
    if not isinstance(tools, dict):
        raise RuntimeError("MCP tool manager is not available for strict validation")
    for name, tool in tools.items():
        metadata = tool.fn_metadata
        if isinstance(metadata, StrictFuncMetadata):
            continue
        tool.fn_metadata = StrictFuncMetadata.model_construct(
            arg_model=metadata.arg_model,
            output_schema=metadata.output_schema,
            output_model=metadata.output_model,
            wrap_output=metadata.wrap_output,
            tool_name=name,
        )
