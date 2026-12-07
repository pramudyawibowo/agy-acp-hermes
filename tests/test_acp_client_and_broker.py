from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from acp_agy_hermes.acp_client import ACPAuthRequiredError, ACPClient
from acp_agy_hermes.config import BridgeConfig, PermissionPolicy
from acp_agy_hermes.service import AntigravityBridgeService

_FAKE_SERVER = str(Path(__file__).resolve().parent / "fake_acp_server.py")


class ACPClientAndBrokerTests(unittest.TestCase):
    def _make_config(self, tmp: Path, **extra) -> BridgeConfig:
        return BridgeConfig(
            command=sys.executable,
            args=(_FAKE_SERVER,),
            default_cwd=tmp,
            allowed_roots=(tmp,),
            state_dir=tmp / "state",
            permission_policy=extra.pop("permission_policy", PermissionPolicy.ALLOW_WORKSPACE_EDITS),
            **extra,
        )

    def test_probe_turn_and_warm_reuse_with_permissions_and_fs_safety(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = self._make_config(root)
            svc = AntigravityBridgeService(cfg)
            try:
                status = svc.get_status(cwd=str(root))
                self.assertTrue(status["ok"])
                self.assertTrue(status["authenticated"])
                self.assertEqual(status["agent_info"]["name"], "Fake Antigravity ACP")

                r1 = svc.delegate(
                    prompt="First task ASK_PERMISSION_EDIT ASK_PERMISSION_EXEC READ_ENV_SECRET",
                    cwd=str(root),
                    conversation_key="conv-1",
                    mode="plan",
                    include_thoughts=True,
                )
                self.assertTrue(r1["ok"], r1)
                self.assertFalse(r1["warm_reused"])
                self.assertIn("ECHO(1,plan):", r1["text"])
                self.assertIn("'optionId': 'allow_1'", r1["text"])
                self.assertIn("'optionId': 'deny_1'", r1["text"])
                self.assertIn("fs_err=-32602", r1["text"])
                self.assertEqual(r1["thoughts"], "Analyzing request.")
                self.assertEqual(len(r1["tool_calls"]), 1)

                r2 = svc.delegate(
                    prompt="Follow up",
                    cwd=str(root),
                    conversation_key="conv-1",
                    continue_conversation=True,
                )
                self.assertTrue(r2["ok"], r2)
                self.assertTrue(r2["warm_reused"])
                self.assertEqual(r2["session_id"], r1["session_id"])
                self.assertIn("ECHO(2,", r2["text"])

                # Simulate process restart / eviction and ensure session resumes
                svc.broker.close_all()
                r3 = svc.delegate(
                    prompt="After restart",
                    cwd=str(root),
                    conversation_key="conv-1",
                    continue_conversation=True,
                )
                self.assertTrue(r3["ok"], r3)
                self.assertFalse(r3["warm_reused"])
                self.assertTrue(r3["resumed"])
                self.assertEqual(r3["session_id"], r1["session_id"])
            finally:
                svc.broker.close_all()

    def test_auth_required_error_surfaces_remediation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = BridgeConfig(
                command=sys.executable,
                args=(_FAKE_SERVER, "--auth-required"),
                default_cwd=root,
                allowed_roots=(root,),
                state_dir=root / "state",
            )
            client = ACPClient(cfg)
            try:
                status = client.probe_status(cwd=root)
                self.assertFalse(status["authenticated"])
                with self.assertRaises(ACPAuthRequiredError):
                    client.run_turn("hello", cwd=root)
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
