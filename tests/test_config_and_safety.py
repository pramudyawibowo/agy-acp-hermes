from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from acp_agy_hermes.config import PermissionPolicy, build_clean_subprocess_env, resolve_acp_args
from acp_agy_hermes.safety import (
    evaluate_permission_request,
    read_confined_text_file,
    resolve_confined_path,
    write_confined_text_file,
)


class ConfigAndSafetyTests(unittest.TestCase):
    def test_clean_env_strips_hermes_secrets(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "PATH": "/usr/bin",
                "TELEGRAM_BOT_TOKEN": "secret-tg",
                "OPENROUTER_API_KEY": "sk-or-secret",
                "GEMINI_API_KEY": "gemini-ok",
            },
            clear=True,
        ):
            env = build_clean_subprocess_env()
            self.assertEqual(env.get("PATH"), "/usr/bin")
            self.assertEqual(env.get("GEMINI_API_KEY"), "gemini-ok")
            self.assertNotIn("TELEGRAM_BOT_TOKEN", env)
            self.assertNotIn("OPENROUTER_API_KEY", env)

    def test_resolve_acp_args_defaults_and_flags(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            args = resolve_acp_args("/usr/local/bin/agy", sandbox=True, disable_telemetry=True)
            self.assertEqual(args, ("acp", "--sandbox", "--disable-telemetry"))

            srv_args = resolve_acp_args("/opt/bin/agy_acp_server.par")
            self.assertEqual(srv_args, ())

    def test_workspace_confinement_blocks_traversal_and_sensitive_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "hello.txt").write_text("line1\nline2\nline3\n", encoding="utf-8")
            (root / ".env").write_text("SECRET=123", encoding="utf-8")

            res = read_confined_text_file("hello.txt", root, line=2, limit=1)
            self.assertEqual(res["content"], "line2\n")

            write_confined_text_file("sub/out.txt", "ok", root)
            self.assertEqual((root / "sub" / "out.txt").read_text(encoding="utf-8"), "ok")

            with self.assertRaises(PermissionError):
                read_confined_text_file(".env", root)

            with self.assertRaises(PermissionError):
                resolve_confined_path("../outside.txt", root)

    def test_permission_policy_evaluation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            edit_req = {
                "toolCall": {"title": "Edit app.py", "kind": "edit", "locations": [{"path": "app.py"}]},
                "options": [
                    {"optionId": "allow_1", "kind": "allow_once"},
                    {"optionId": "deny_1", "kind": "reject_once"},
                ],
            }
            exec_req = {
                "toolCall": {"title": "Run pytest", "kind": "execute"},
                "options": [
                    {"optionId": "allow_1", "kind": "allow_once"},
                    {"optionId": "deny_1", "kind": "reject_once"},
                ],
            }

            res_edit, audit_edit = evaluate_permission_request(
                edit_req, policy=PermissionPolicy.ALLOW_WORKSPACE_EDITS, cwd=root
            )
            self.assertEqual(res_edit["outcome"]["optionId"], "allow_1")
            self.assertEqual(audit_edit["decision"], "allowed")

            res_exec, audit_exec = evaluate_permission_request(
                exec_req, policy=PermissionPolicy.ALLOW_WORKSPACE_EDITS, cwd=root
            )
            self.assertEqual(res_exec["outcome"]["optionId"], "deny_1")
            self.assertEqual(audit_exec["decision"], "denied")

            res_ro, _ = evaluate_permission_request(edit_req, policy=PermissionPolicy.ALLOW_READ_ONLY, cwd=root)
            self.assertEqual(res_ro["outcome"]["optionId"], "deny_1")


if __name__ == "__main__":
    unittest.main()
