from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from acp_agy_hermes.config import BridgeConfig
from acp_agy_hermes.mcp_server import MCPStdioServer
from acp_agy_hermes.service import AntigravityBridgeService

_FAKE_SERVER = str(Path(__file__).resolve().parent / "fake_acp_server.py")
_PLUGIN_DIR = Path(__file__).resolve().parents[1] / "hermes-plugin" / "antigravity-acp-subagent"


class _FakeHermesContext:
    def __init__(self, settings: dict) -> None:
        self.settings = settings
        self.tools: dict[str, dict] = {}
        self.hooks: dict[str, list] = {}
        self.commands: dict[str, dict] = {}
        self.cli_commands: dict[str, dict] = {}
        self.skills: dict[str, Path] = {}

    def get_config(self, key: str, default=None):
        return self.settings.get(key, default)

    def register_tool(self, *, name: str, toolset: str, schema: dict, handler, check_fn=None) -> None:
        self.tools[name] = {"toolset": toolset, "schema": schema, "handler": handler, "check_fn": check_fn}

    def register_hook(self, name: str, fn) -> None:
        self.hooks.setdefault(name, []).append(fn)

    def register_command(self, name: str, handler, description: str = "", args_hint: str = "") -> None:
        self.commands[name] = {"handler": handler, "description": description, "args_hint": args_hint}

    def register_cli_command(self, *, name: str, help: str, setup_fn, handler_fn) -> None:
        self.cli_commands[name] = {"help": help, "setup_fn": setup_fn, "handler_fn": handler_fn}

    def register_skill(self, name: str, skill_md: Path) -> None:
        self.skills[name] = skill_md


class MCPAndHermesPluginTests(unittest.TestCase):
    def test_mcp_stdio_server_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = BridgeConfig(
                command=sys.executable,
                args=(_FAKE_SERVER,),
                default_cwd=root,
                allowed_roots=(root,),
                state_dir=root / "state",
            )
            svc = AntigravityBridgeService(cfg)
            server = MCPStdioServer(svc)
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "antigravity_status", "arguments": {}}},
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "antigravity_delegate", "arguments": {"prompt": "Hello MCP"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "antigravity_sessions", "arguments": {"action": "list"}},
                },
            ]
            stdin = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
            stdout = io.StringIO()
            server.serve(stdin=stdin, stdout=stdout)

            replies = [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]
            self.assertEqual([r["id"] for r in replies], [1, 2, 3, 4, 5])
            self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "acp-agy-hermes")
            self.assertEqual({t["name"] for t in replies[1]["result"]["tools"]}, {
                "antigravity_delegate",
                "antigravity_status",
                "antigravity_sessions",
            })

            status_payload = json.loads(replies[2]["result"]["content"][0]["text"])
            self.assertTrue(status_payload["ok"])
            self.assertTrue(status_payload["authenticated"])

            delegate_payload = json.loads(replies[3]["result"]["content"][0]["text"])
            self.assertTrue(delegate_payload["ok"])
            self.assertIn("Hello MCP", delegate_payload["text"])

            sessions_payload = json.loads(replies[4]["result"]["content"][0]["text"])
            self.assertEqual(len(sessions_payload["sessions"]), 1)

    def test_hermes_directory_plugin_registration_and_cleanup_hook(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            spec = importlib.util.spec_from_file_location("antigravity_acp_subagent_test", _PLUGIN_DIR / "__init__.py")
            mod = importlib.util.module_from_spec(spec)
            assert spec and spec.loader
            spec.loader.exec_module(mod)

            ctx = _FakeHermesContext(
                {
                    "agy_command": sys.executable,
                    "default_mode": "plan",
                    "allowed_roots": [str(root)],
                }
            )
            # Supply args/state via env since config_schema focuses on user settings
            import os
            from unittest import mock

            with mock.patch.dict(
                os.environ,
                {
                    "AGY_ACP_ARGS": _FAKE_SERVER,
                    "AGY_ACP_DEFAULT_CWD": str(root),
                    "AGY_ACP_STATE_DIR": str(root / "plugin-state"),
                },
            ):
                svc = mod.register(ctx)
                try:
                    self.assertEqual(set(ctx.tools.keys()), {
                        "antigravity_delegate",
                        "antigravity_status",
                        "antigravity_sessions",
                    })
                    self.assertIn("on_session_finalize", ctx.hooks)
                    self.assertIn("agy", ctx.commands)
                    self.assertIn("antigravity", ctx.cli_commands)
                    self.assertIn("antigravity-acp", ctx.skills)

                    raw_res = ctx.tools["antigravity_delegate"]["handler"](
                        {"prompt": "Plugin hello", "cwd": str(root)},
                        conversation_id="hermes-conv-42",
                    )
                    res = json.loads(raw_res)
                    self.assertTrue(res["ok"])
                    self.assertIn("ECHO(1,plan): Plugin hello", res["text"])
                    self.assertEqual(len(svc.broker.warm_session_ids()), 1)

                    # Finalizing Hermes session cleans up warm child process
                    for hook in ctx.hooks["on_session_finalize"]:
                        hook(session_id="hermes-conv-42")
                    self.assertEqual(svc.broker.warm_session_ids(), [])
                finally:
                    svc.broker.close_all()


if __name__ == "__main__":
    unittest.main()
