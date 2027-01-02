"""The Model Context Protocol, as much of it as serving tools takes (SPEC 6.5b).

Written out rather than taken from the SDK: without sessions, streams or anything sent by the
server on its own, the protocol is a handful of JSON-RPC methods answered with plain JSON.

Two generations are spoken. Since 2026-07-28 every request stands alone and names its version
in `_meta`; before that a client opens with `initialize`. Neither needs state kept here.
"""

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from fastapi.encoders import jsonable_encoder

from app.log import request_id
from app.services import agent_tools
from app.services.agent_tools import Context
from app.services.errors import AppError

logger = logging.getLogger(__name__)

MODERN_VERSION = "2026-07-28"
# Newest first: what an older client is offered when it asks for something unknown.
LEGACY_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
SERVER_INFO = {"name": "ai-document-router", "title": "AI Document Router", "version": "1.0.0"}
CAPABILITIES: dict[str, object] = {"tools": {}}

_META = "io.modelcontextprotocol/"

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
HEADER_MISMATCH = -32020
UNSUPPORTED_VERSION = -32022


@dataclass(frozen=True)
class Reply:
    status: int
    # None: nothing to say, as to a notification.
    body: dict[str, object] | None = None


class _Refused(Exception):
    def __init__(
        self, code: int, message: str, *, status: int = 200, data: dict[str, object] | None = None
    ) -> None:
        self.error: dict[str, object] = {"code": code, "message": message}
        if data is not None:
            self.error["data"] = data
        self.status = status
        super().__init__(message)


def handle(context: Context, body: bytes, headers: Mapping[str, str]) -> Reply:
    try:
        message = json.loads(body)
    except ValueError:
        return _error(None, _Refused(PARSE_ERROR, "The body isn't JSON.", status=400))
    if not isinstance(message, dict) or not isinstance(message.get("method"), str):
        # A batch ends up here too; the protocol dropped them in 2025-06-18.
        refused = _Refused(INVALID_REQUEST, "Expected one JSON-RPC request.", status=400)
        return _error(None, refused)
    if "id" not in message:
        return Reply(202)

    rid = message["id"]
    try:
        params = message.get("params") or {}
        if not isinstance(params, dict):
            raise _Refused(INVALID_PARAMS, "params must be an object.")
        modern = _is_modern(message["method"], params, headers)
        result = _dispatch(context, message["method"], params, modern)
    except _Refused as exc:
        return _error(rid, exc)
    if modern:
        result = {"resultType": "complete", **result, "_meta": {f"{_META}serverInfo": SERVER_INFO}}
    return Reply(200, {"jsonrpc": "2.0", "id": rid, "result": result})


def _error(rid: object, refused: _Refused) -> Reply:
    return Reply(refused.status, {"jsonrpc": "2.0", "id": rid, "error": refused.error})


def _is_modern(method: str, params: dict[str, Any], headers: Mapping[str, str]) -> bool:
    """Which generation a request belongs to, refusing one that contradicts itself."""
    meta = params.get("_meta")
    version = meta.get(f"{_META}protocolVersion") if isinstance(meta, dict) else None
    header = headers.get("mcp-protocol-version")
    if version is None:
        if method == "initialize" or header is None or header in LEGACY_VERSIONS:
            return False
        version = header
    if version != MODERN_VERSION:
        raise _Refused(
            UNSUPPORTED_VERSION,
            f"Protocol version {version} isn't supported.",
            status=400,
            data={"supported": [MODERN_VERSION, *LEGACY_VERSIONS], "requested": str(version)},
        )
    # A proxy may have judged the request by its headers, so they must say what the body says.
    expected = {"mcp-protocol-version": version, "mcp-method": method}
    if method == "tools/call":
        expected["mcp-name"] = str(params.get("name"))
    for name, value in expected.items():
        if headers.get(name) != value:
            raise _Refused(
                HEADER_MISMATCH, f"The {name} header doesn't match the body.", status=400
            )
    return True


def _dispatch(
    context: Context, method: str, params: dict[str, Any], modern: bool
) -> dict[str, object]:
    if method == "server/discover" and modern:
        return {
            "supportedVersions": [MODERN_VERSION, *LEGACY_VERSIONS],
            "capabilities": CAPABILITIES,
            "instructions": agent_tools.INSTRUCTIONS,
            **_cacheable(),
        }
    if method == "initialize" and not modern:
        asked = params.get("protocolVersion")
        return {
            "protocolVersion": asked if asked in LEGACY_VERSIONS else LEGACY_VERSIONS[0],
            "capabilities": CAPABILITIES,
            "serverInfo": SERVER_INFO,
            "instructions": agent_tools.INSTRUCTIONS,
        }
    if method == "ping" and not modern:
        return {}
    if method == "tools/list":
        listed = [tool.describe() for tool in agent_tools.tools_for(context.caller.access)]
        return {"tools": listed, **(_cacheable() if modern else {})}
    if method == "tools/call":
        return _call_tool(context, params)
    raise _Refused(METHOD_NOT_FOUND, f"Unknown method {method}.", status=404 if modern else 200)


def _cacheable() -> dict[str, object]:
    # Private: which tools there are depends on the token.
    return {"ttlMs": 300_000, "cacheScope": "private"}


def _call_tool(context: Context, params: dict[str, Any]) -> dict[str, object]:
    """Failures come back as a result, not a protocol error, so the model gets to read them."""
    tool = agent_tools.find(str(params.get("name")))
    if tool is None:
        raise _Refused(INVALID_PARAMS, f"Unknown tool {params.get('name')}.")
    try:
        result = agent_tools.call(context, tool, params.get("arguments") or {})
    except AppError as exc:
        context.session.rollback()
        logger.info("Agent tool %s refused: %s", tool.name, exc.code)
        return _content(f"{exc.message} ({exc.code})", failed=True)
    except Exception:
        context.session.rollback()
        logger.exception("Agent tool %s failed", tool.name)
        rid = request_id()
        reference = f" (reference {rid})" if rid else ""
        return _content(f"Something went wrong on the server{reference}.", failed=True)
    logger.info("Agent tool %s by '%s'", tool.name, context.caller.token_name)
    return _content(json.dumps(jsonable_encoder(result), ensure_ascii=False), failed=False)


def _content(text: str, *, failed: bool) -> dict[str, object]:
    return {"content": [{"type": "text", "text": text}], "isError": failed}
