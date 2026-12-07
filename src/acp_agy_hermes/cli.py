"""Command-line management and MCP entrypoint for acp-agy-hermes."""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Sequence

from .config import BridgeConfig, resolve_official_agy_command
from .mcp_server import MCPStdioServer
from .service import AntigravityBridgeService


def _cmd_doctor(args: argparse.Namespace) -> int:
    cfg = BridgeConfig.from_env()
    svc = AntigravityBridgeService(cfg)
    status = svc.get_status(cwd=args.cwd, check_session=not args.no_session_probe)
    print(json.dumps(status, indent=2, ensure_ascii=False))
    if not status.get("ok"):
        return 1
    if not args.no_session_probe and status.get("authenticated") is False:
        return 2
    return 0


def _cmd_login(_args: argparse.Namespace) -> int:
    cmd = resolve_official_agy_command()
    print(f"Launching official Google Antigravity terminal login: {cmd} acp --login", file=sys.stderr)
    completed = subprocess.run([cmd, "acp", "--login"], check=False)
    return int(completed.returncode)


def _cmd_models(args: argparse.Namespace) -> int:
    cfg = BridgeConfig.from_env()
    svc = AntigravityBridgeService(cfg)
    status = svc.get_status(cwd=args.cwd, check_session=True)
    if not status.get("ok"):
        print(json.dumps(status, indent=2, ensure_ascii=False), file=sys.stderr)
        return 1
    out = {
        "authenticated": status.get("authenticated"),
        "tier": status.get("tier"),
        "current_model_id": status.get("current_model_id"),
        "models": status.get("models"),
        "modes": status.get("modes"),
        "config_options": status.get("config_options"),
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if status.get("authenticated") else 2


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = BridgeConfig.from_env()
    svc = AntigravityBridgeService(cfg)
    res = svc.delegate(
        prompt=args.prompt,
        cwd=args.cwd,
        session_id=args.session_id,
        continue_conversation=False,
        model=args.model or "",
        thought_level=args.thought_level or "",
        mode=args.mode or "",
        timeout_seconds=args.timeout,
        include_thoughts=args.thoughts,
    )
    svc.broker.close_all()
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if not res.get("ok"):
            print(f"ERROR: {res.get('error')}", file=sys.stderr)
            if res.get("remediation"):
                print(res["remediation"], file=sys.stderr)
            return 1
        print(res.get("text", ""))
    return 0 if res.get("ok") else 1


def _cmd_sessions(args: argparse.Namespace) -> int:
    cfg = BridgeConfig.from_env()
    svc = AntigravityBridgeService(cfg)
    res = svc.manage_sessions(
        action=args.action,
        session_id=args.session_id,
        cwd=args.cwd,
        include_remote=args.remote,
    )
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def _cmd_mcp(_args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    server = MCPStdioServer()
    return server.serve()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="acp-agy-hermes",
        description="Official Google Antigravity ACP (`agy acp`) Subagent & MCP Bridge for Hermes Agent",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Verify `agy acp`, auth state, and live ACP capabilities")
    p_doc.add_argument("--cwd", default=None, help="Workspace directory to probe")
    p_doc.add_argument("--no-session-probe", action="store_true", help="Only run ACP initialize probe")
    p_doc.set_defaults(func=_cmd_doctor)

    p_login = sub.add_parser("login", help="Run official `agy acp --login` (headless/SSH code paste)")
    p_login.set_defaults(func=_cmd_login)

    p_models = sub.add_parser("models", help="Inspect live models, thinking levels, and modes from `agy acp`")
    p_models.add_argument("--cwd", default=None, help="Workspace directory")
    p_models.set_defaults(func=_cmd_models)

    p_run = sub.add_parser("run", help="Send a prompt through official `agy acp`")
    p_run.add_argument("--prompt", "-p", required=True, help="Prompt text")
    p_run.add_argument("--cwd", default=None, help="Working directory")
    p_run.add_argument("--session-id", default=None, help="Resume an existing Antigravity sessionId")
    p_run.add_argument("--model", default="", help="Model ID")
    p_run.add_argument("--thought-level", default="", help="Thinking level (low|medium|high|xhigh)")
    p_run.add_argument("--mode", default="", help="Mode (default|accept-edits|auto|plan)")
    p_run.add_argument("--timeout", type=float, default=None, help="Timeout seconds")
    p_run.add_argument("--thoughts", action="store_true", help="Include thought summary in JSON output")
    p_run.add_argument("--json", action="store_true", help="Print full JSON result")
    p_run.set_defaults(func=_cmd_run)

    p_sess = sub.add_parser("sessions", help="List or close Antigravity ACP sessions")
    p_sess.add_argument("action", nargs="?", default="list", choices=["list", "close", "close_all"])
    p_sess.add_argument("--session-id", default=None)
    p_sess.add_argument("--cwd", default=None)
    p_sess.add_argument("--remote", action="store_true", help="Also query remote `session/list`")
    p_sess.set_defaults(func=_cmd_sessions)

    p_mcp = sub.add_parser("mcp", help="Run the stdio MCP server exposing Antigravity ACP tools")
    p_mcp.set_defaults(func=_cmd_mcp)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
