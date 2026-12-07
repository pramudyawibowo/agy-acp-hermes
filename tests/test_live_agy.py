"""Opt-in live integration test against the real installed `agy acp` binary.

Run with: AGY_LIVE_ACP_TEST=1 python -m unittest tests.test_live_agy -v
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from acp_agy_hermes.config import BridgeConfig, PermissionPolicy
from acp_agy_hermes.service import AntigravityBridgeService


@unittest.skipUnless(os.environ.get("AGY_LIVE_ACP_TEST") == "1", "Set AGY_LIVE_ACP_TEST=1 to run live agy acp test")
class LiveAgyACPTests(unittest.TestCase):
    def test_live_doctor_and_two_turn_resume(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            root = Path(td)
            (root / "sample.txt").write_text("alpha-beta-gamma\n", encoding="utf-8")
            cfg = BridgeConfig.from_env(
                {
                    "default_cwd": str(root),
                    "allowed_roots": [str(root)],
                    "state_dir": str(root / "state"),
                    "default_mode": "plan",
                    "permission_policy": PermissionPolicy.ALLOW_READ_ONLY.value,
                    "timeout_seconds": 120.0,
                }
            )
            svc = AntigravityBridgeService(cfg)
            try:
                status = svc.get_status(cwd=str(root), check_session=True)
                self.assertTrue(status["ok"], status)
                self.assertTrue(status["authenticated"], status)
                self.assertGreater(len(status.get("models") or []), 0)

                r1 = svc.delegate(
                    prompt="Remember the token BLUEBERRY42 and reply with exactly ACK1.",
                    cwd=str(root),
                    conversation_key="live-conv-1",
                    mode="plan",
                )
                self.assertTrue(r1["ok"], r1)
                self.assertIn("ACK1", r1["text"])

                # Force cold resume across a fresh `agy acp` subprocess
                svc.broker.close_all()
                r2 = svc.delegate(
                    prompt="What token did I ask you to remember? Reply with only that token.",
                    cwd=str(root),
                    conversation_key="live-conv-1",
                    continue_conversation=True,
                    mode="plan",
                )
                self.assertTrue(r2["ok"], r2)
                self.assertTrue(r2["resumed"])
                self.assertEqual(r2["session_id"], r1["session_id"])
                self.assertIn("BLUEBERRY42", r2["text"])
            finally:
                svc.broker.close_all()


if __name__ == "__main__":
    unittest.main()
