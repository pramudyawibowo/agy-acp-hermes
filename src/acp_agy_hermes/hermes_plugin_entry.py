"""Native Hermes Agent plugin wiring for official Google Antigravity ACP subagent tools."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

from .config import BridgeConfig, resolve_official_agy_command
from .service import AntigravityBridgeService

logger = logging.getLogger(__name__)

TOOL_SCHEMAS = {
    "antigravity_delegate": {
        "name": "antigravity_delegate",
        "description": (
            "Delegate a coding, refactoring, debugging, or codebase analysis task to Google's official "
            "Antigravity ACP agent (`agy acp`). Runs the unmodified official Antigravity runtime as a subagent "
            "in the project workspace. Use `mode='plan'` for read-only analysis/planning, or "
            "`mode='accept-edits'` / `'auto'` for workspace edits."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "Task instructions for Google Antigravity.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Optional workspace path; defaults to the active Hermes session working directory.",
                },
                "session_id": {
                    "type": "string",
                    "description": "Optional Antigravity ACP sessionId to explicitly resume.",
                },
                "continue_conversation": {
                    "type": "boolean",
                    "description": "Reuse/resume the Antigravity session linked to this Hermes conversation (default true).",
                },
                "reset_session": {
                    "type": "boolean",
                    "description": "Start a brand new Antigravity session instead of resuming.",
                },
                "model": {
                    "type": "string",
                    "description": "Optional model id (e.g. 'gemini-4-hydrogen').",
                },
                "thought_level": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "xhigh"],
                    "description": "Optional thinking level.",
                },
                "mode": {
                    "type": "string",
                    "enum": ["default", "accept-edits", "auto", "plan"],
                    "description": "Antigravity execution mode.",
                },
                "timeout_seconds": {
                    "type": "number",
                    "description": "Optional timeout in seconds.",
                },
                "include_thoughts": {
                    "type": "boolean",
                    "description": "Include Antigravity thinking summary in the JSON response.",
                },
            },
            "required": ["prompt"],
        },
    },
    "antigravity_status": {
        "name": "antigravity_status",
        "description": (
            "Check Google Antigravity official ACP CLI (`agy acp`) readiness, authentication state, "
            "subscription tier, and live available models, thinking levels, and execution modes."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "cwd": {
                    "type": "string",
                    "description": "Optional workspace path to probe.",
                },
                "check_session": {
                    "type": "boolean",
                    "description": "Whether to run a lightweight session/new + session/close probe (default true).",
                },
            },
        },
    },
    "antigravity_sessions": {
        "name": "antigravity_sessions",
        "description": "List active/saved Antigravity ACP sessions or close one/all sessions.",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "close", "close_all"],
                    "description": "Action to perform (default 'list').",
                },
                "session_id": {
                    "type": "string",
                    "description": "Target Antigravity sessionId when action='close'.",
                },
                "cwd": {
                    "type": "string",
                    "description": "Workspace directory when include_remote=true.",
                },
                "include_remote": {
                    "type": "boolean",
                    "description": "Also query `session/list` on `agy acp`.",
                },
            },
        },
    },
}


def _resolve_hermes_cwd() -> str | None:
    try:
        from agent.runtime_cwd import resolve_agent_cwd  # type: ignore

        path = resolve_agent_cwd()
        if path:
            return str(path)
    except Exception:
        pass
    return None


def _resolve_plugin_state_dir() -> str | None:
    try:
        from plugins.plugin_storage import plugin_data_dir  # type: ignore

        return str(plugin_data_dir("antigravity-acp-subagent"))
    except Exception:
        return None


def _build_config_from_ctx(ctx: Any) -> BridgeConfig:
    overrides: dict[str, Any] = {}
    if ctx is not None and hasattr(ctx, "get_config"):
        mapping = {
            "agy_command": "command",
            "default_mode": "default_mode",
            "default_model": "default_model",
            "default_thought_level": "default_thought_level",
            "permission_policy": "permission_policy",
            "sandbox": "sandbox",
            "timeout_seconds": "timeout_seconds",
            "max_warm_sessions": "max_warm_sessions",
            "session_idle_ttl_seconds": "session_idle_ttl_seconds",
            "allowed_roots": "allowed_roots",
        }
        for cfg_key, field_key in mapping.items():
            val = ctx.get_config(cfg_key, default=None)
            if val not in (None, "", []):
                overrides[field_key] = val

    if "state_dir" not in overrides:
        if pdir := _resolve_plugin_state_dir():
            overrides["state_dir"] = pdir

    if "default_cwd" not in overrides:
        if hcwd := _resolve_hermes_cwd():
            overrides["default_cwd"] = hcwd

    return BridgeConfig.from_env(overrides)


def register(ctx: Any, *, plugin_dir: Path | None = None) -> AntigravityBridgeService:
    """Register Antigravity ACP subagent tools, hooks, commands, and skills on Hermes `ctx`."""
    service = AntigravityBridgeService(_build_config_from_ctx(ctx))

    def _handle_delegate(args: dict[str, Any], **kwargs: Any) -> str:
        try:
            conv_key = str(kwargs.get("conversation_id") or kwargs.get("session_id") or "")
            cwd = args.get("cwd") or _resolve_hermes_cwd()
            result = service.delegate(
                prompt=str(args.get("prompt") or ""),
                cwd=cwd,
                session_id=args.get("session_id"),
                conversation_key=conv_key,
                continue_conversation=bool(args.get("continue_conversation", True)),
                reset_session=bool(args.get("reset_session", False)),
                model=str(args.get("model") or ""),
                thought_level=str(args.get("thought_level") or ""),
                mode=str(args.get("mode") or ""),
                timeout_seconds=args.get("timeout_seconds"),
                include_thoughts=bool(args.get("include_thoughts", False)),
            )
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    def _handle_status(args: dict[str, Any], **kwargs: Any) -> str:
        try:
            cwd = args.get("cwd") or _resolve_hermes_cwd()
            result = service.get_status(
                cwd=cwd,
                check_session=bool(args.get("check_session", True)),
            )
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    def _handle_sessions(args: dict[str, Any], **kwargs: Any) -> str:
        try:
            cwd = args.get("cwd") or _resolve_hermes_cwd()
            result = service.manage_sessions(
                action=str(args.get("action") or "list"),
                session_id=args.get("session_id"),
                cwd=cwd,
                include_remote=bool(args.get("include_remote", False)),
            )
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)

    ctx.register_tool(
        name="antigravity_delegate",
        toolset="antigravity",
        schema=TOOL_SCHEMAS["antigravity_delegate"],
        handler=_handle_delegate,
    )
    ctx.register_tool(
        name="antigravity_status",
        toolset="antigravity",
        schema=TOOL_SCHEMAS["antigravity_status"],
        handler=_handle_status,
    )
    ctx.register_tool(
        name="antigravity_sessions",
        toolset="antigravity",
        schema=TOOL_SCHEMAS["antigravity_sessions"],
        handler=_handle_sessions,
    )

    def _cleanup_hermes_session(**kwargs: Any) -> None:
        sid = str(kwargs.get("session_id") or "")
        if sid:
            try:
                service.broker.close_conversation(sid)
            except Exception as exc:
                logger.debug("Ignoring Antigravity session cleanup error for %s: %s", sid, exc)

    if hasattr(ctx, "register_hook"):
        ctx.register_hook("on_session_finalize", _cleanup_hermes_session)
        ctx.register_hook("on_session_reset", _cleanup_hermes_session)

    if hasattr(ctx, "register_command"):
        def _slash_agy(raw_args: str, *, session_id: str = "", **kwargs: Any) -> str:
            text = (raw_args or "").strip()
            if not text or text == "status":
                return json.dumps(service.get_status(cwd=_resolve_hermes_cwd()), indent=2, ensure_ascii=False)
            if text == "sessions":
                return json.dumps(service.manage_sessions(action="list"), indent=2, ensure_ascii=False)
            if text.startswith("close"):
                target = text[len("close"):].strip()
                if target == "all":
                    return json.dumps(service.manage_sessions(action="close_all"), indent=2, ensure_ascii=False)
                if target:
                    return json.dumps(
                        service.manage_sessions(action="close", session_id=target),
                        indent=2,
                        ensure_ascii=False,
                    )
                if session_id:
                    closed = service.broker.close_conversation(session_id)
                    return json.dumps({"ok": True, "conversation_id": session_id, "closed": closed})
                return "Usage: /agy close <session_id|all>"
            res = service.delegate(
                prompt=text,
                cwd=_resolve_hermes_cwd(),
                conversation_key=session_id,
                continue_conversation=True,
            )
            if not res.get("ok"):
                return f"Antigravity ACP error: {res.get('error')}"
            return str(res.get("text") or "(empty response)")

        ctx.register_command(
            "agy",
            handler=_slash_agy,
            description="Check or prompt Google Antigravity official ACP (`status`, `sessions`, `close`, or `<prompt>`)",
            args_hint="[status|sessions|close <id|all>|<prompt>]",
        )

    if hasattr(ctx, "register_cli_command"):
        def _cli_handler(args: Any) -> int:
            sub = getattr(args, "antigravity_cmd", None)
            if sub == "login":
                cmd = resolve_official_agy_command(service.config.command)
                return int(subprocess.run([cmd, "acp", "--login"], check=False).returncode)
            if sub == "sessions":
                print(json.dumps(service.manage_sessions(action="list"), indent=2, ensure_ascii=False))
                return 0
            print(json.dumps(service.get_status(), indent=2, ensure_ascii=False))
            return 0

        def _cli_setup(subparser: Any) -> None:
            subs = subparser.add_subparsers(dest="antigravity_cmd")
            subs.add_parser("status", help="Check official `agy acp` status and models")
            subs.add_parser("login", help="Run official `agy acp --login` terminal auth")
            subs.add_parser("sessions", help="List saved/warm Antigravity ACP sessions")
            subparser.set_defaults(func=_cli_handler)

        ctx.register_cli_command(
            name="antigravity",
            help="Manage Google Antigravity official ACP (`agy acp`) subagent integration",
            setup_fn=_cli_setup,
            handler_fn=_cli_handler,
        )

    if hasattr(ctx, "register_skill"):
        base_dir = plugin_dir or (Path(__file__).resolve().parents[2] / "hermes-plugin" / "antigravity-acp-subagent")
        skills_dir = base_dir / "skills"
        if skills_dir.is_dir():
            for child in sorted(skills_dir.iterdir()):
                skill_md = child / "SKILL.md"
                if child.is_dir() and skill_md.is_file():
                    ctx.register_skill(child.name, skill_md)

    return service
