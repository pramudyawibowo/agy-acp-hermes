"""Pure-stdlib MCP (Model Context Protocol) JSON-RPC 2.0 stdio server for `agy acp`."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any, TextIO

from . import __version__
from .config import BridgeConfig
from .service import AntigravityBridgeService

logger = logging.getLogger(__name__)

MCP_TOOLS = [
    {
        "name": "antigravity_delegate",
        "description": (
            "Delegate a software engineering, code review, debugging, or codebase analysis task to Google's "
            "official Antigravity ACP agent (`agy acp`). Antigravity runs with its own official runtime, tools, "
            "workspace context, and session memory. Prefer `mode='plan'` for read-only planning/review and "
            "`mode='accept-edits'` or `'auto'` for workspace implementation tasks."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Clear instructions for Antigravity ACP to execute.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Absolute working directory for Antigravity. Defaults to server/workspace default.",
                },
                "session_id": {
                    "type": "string",
                    "description": "Optional Antigravity ACP sessionId to resume instead of starting a new session.",
                },
                "reset_session": {
                    "type": "boolean",
                    "description": "If true, start a fresh Antigravity session instead of resuming.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional model ID from `antigravity_status` (e.g. 'gemini-4-hydrogen').",
                },
                "thought_level": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "xhigh"],
                    "description": "Optional Antigravity thinking level.",
                },
                "mode": {
                    "type": "string",
                    "enum": ["default", "accept-edits", "auto", "plan"],
                    "description": "Antigravity execution mode.",
                },
                "timeout_seconds": {
                    "type": "number",
                    "description": "Turn timeout in seconds (default from AGY_ACP_TIMEOUT_SECONDS).",
                },
                "include_thoughts": {
                    "type": "boolean",
                    "description": "Include Antigravity reasoning summary in the returned JSON payload.",
                },
            },
            "required": ["prompt"],
        },
        "annotations": {
            "title": "Delegate to Google Antigravity (Official ACP)",
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    },
    {
        "name": "antigravity_status",
        "description": (
            "Check Google Antigravity official CLI (`agy acp`) installation, ACP initialize capabilities, "
            "authentication status, active tier, and live available models/modes/thinking levels."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "cwd": {
                    "type": "string",
                    "description": "Optional workspace path for probing live session models/modes.",
                },
                "check_session": {
                    "type": "boolean",
                    "description": "Whether to open and close a lightweight session probe (default true).",
                },
            },
        },
        "annotations": {
            "title": "Check Antigravity ACP Status",
            "readOnlyHint": True,
            "destructiveHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "antigravity_sessions",
        "description": (
            "List saved/warm Google Antigravity ACP sessions or close one/all sessions to free resources."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "close", "close_all"],
                    "description": "Session management action (default 'list').",
                },
                "session_id": {
                    "type": "string",
                    "description": "Antigravity sessionId to close when action='close'.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Workspace directory used when include_remote=true.",
                },
                "include_remote": {
                    "type": "boolean",
                    "description": "Also query `session/list` on the official `agy acp` server.",
                },
            },
        },
        "annotations": {
            "title": "Manage Antigravity ACP Sessions",
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": False,
        },
    },
]


class MCPStdioServer:
    """JSON-RPC 2.0 stdio MCP server exposing Antigravity ACP subagent tools."""

    def __init__(self, service: AntigravityBridgeService | None = None) -> None:
        self.service = service or AntigravityBridgeService(BridgeConfig.from_env())

    def handle_request(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        msg_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # Notifications have no id and require no reply.
        if msg_id is None:
            return None

        if method == "initialize":
            client_proto = str(params.get("protocolVersion") or "2024-11-05")
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": client_proto,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "acp-agy-hermes", "version": __version__},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": MCP_TOOLS}}

        if method == "tools/call":
            name = str(params.get("name") or "")
            args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            result_dict, is_error = self._dispatch_tool(name, args)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result_dict, ensure_ascii=False)}],
                    "isError": is_error,
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        if name == "antigravity_delegate":
            res = self.service.delegate(
                prompt=str(args.get("prompt") or ""),
                cwd=args.get("cwd"),
                session_id=args.get("session_id"),
                continue_conversation=bool(args.get("continue_conversation", False)),
                reset_session=bool(args.get("reset_session", False)),
                model=str(args.get("model") or ""),
                thought_level=str(args.get("thought_level") or ""),
                mode=str(args.get("mode") or ""),
                timeout_seconds=args.get("timeout_seconds"),
                include_thoughts=bool(args.get("include_thoughts", False)),
            )
            return res, not bool(res.get("ok"))

        if name == "antigravity_status":
            res = self.service.get_status(
                cwd=args.get("cwd"),
                check_session=bool(args.get("check_session", True)),
            )
            return res, not bool(res.get("ok"))

        if name == "antigravity_sessions":
            res = self.service.manage_sessions(
                action=str(args.get("action") or "list"),
                session_id=args.get("session_id"),
                cwd=args.get("cwd"),
                include_remote=bool(args.get("include_remote", False)),
            )
            return res, not bool(res.get("ok"))

        return {"ok": False, "error": f"Unknown tool: {name}"}, True

    def serve(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        try:
            for line in in_stream:
                raw = line.strip()
                if not raw:
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError as exc:
                    err = {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Parse error: {exc}"},
                    }
                    out_stream.write(json.dumps(err) + "\n")
                    out_stream.flush()
                    continue

                if not isinstance(msg, dict):
                    continue
                reply = self.handle_request(msg)
                if reply is not None:
                    out_stream.write(json.dumps(reply, ensure_ascii=False) + "\n")
                    out_stream.flush()
        finally:
            self.service.broker.close_all()
        return 0
