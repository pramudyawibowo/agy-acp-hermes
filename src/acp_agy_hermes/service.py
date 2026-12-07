"""Shared orchestration service used by both the Hermes plugin and MCP server."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from .acp_client import ACPAuthRequiredError, ACPClient, ACPError
from .config import BridgeConfig, PermissionPolicy
from .session_store import SessionBroker

logger = logging.getLogger(__name__)


class AntigravityBridgeService:
    """High-level coordinator wrapping official `agy acp` subagent sessions."""

    def __init__(self, config: BridgeConfig | None = None, *, broker: SessionBroker | None = None) -> None:
        self.config = config or BridgeConfig.from_env()
        self.broker = broker or SessionBroker(self.config)

    def _resolve_cwd(self, raw_cwd: str | None) -> Path:
        if raw_cwd and raw_cwd.strip():
            target = Path(raw_cwd).expanduser().resolve()
        else:
            target = self.config.default_cwd.resolve()
        if not target.exists():
            raise FileNotFoundError(f"Working directory does not exist: {target}")
        if not target.is_dir():
            raise NotADirectoryError(f"Working directory is not a directory: {target}")
        if self.config.allowed_roots:
            allowed = False
            for root in self.config.allowed_roots:
                try:
                    target.relative_to(root.resolve())
                    allowed = True
                    break
                except ValueError:
                    continue
            if not allowed:
                raise PermissionError(
                    f"Working directory {target} is outside AGY_ACP_ALLOWED_ROOTS={[str(r) for r in self.config.allowed_roots]}"
                )
        return target

    def delegate(
        self,
        *,
        prompt: str,
        cwd: str | None = None,
        session_id: str | None = None,
        conversation_key: str = "",
        continue_conversation: bool = True,
        reset_session: bool = False,
        model: str = "",
        thought_level: str = "",
        mode: str = "",
        permission_policy: str | None = None,
        timeout_seconds: float | None = None,
        include_thoughts: bool = False,
    ) -> dict[str, Any]:
        """Run or continue an official Antigravity ACP subagent turn."""
        if not prompt or not prompt.strip():
            return {"ok": False, "error": "Prompt must be non-empty."}

        try:
            target_cwd = self._resolve_cwd(cwd)
            policy = PermissionPolicy.parse(permission_policy) if permission_policy else self.config.permission_policy
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

        target_session_id = (session_id or "").strip() or None
        if reset_session and target_session_id:
            self.broker.close_session(target_session_id)
            target_session_id = None
        elif reset_session and conversation_key:
            self.broker.close_conversation(conversation_key)
        elif target_session_id is None and continue_conversation and conversation_key:
            stored = self.broker.registry.resolve_for_conversation(conversation_key)
            if stored and Path(stored.cwd).resolve() == target_cwd:
                target_session_id = stored.session_id

        client, was_warm = self.broker.acquire_client(session_id=target_session_id, cwd=target_cwd)
        try:
            result = client.run_turn(
                prompt,
                cwd=target_cwd,
                session_id=target_session_id,
                model=model,
                thought_level=thought_level,
                mode=mode,
                permission_policy=policy,
                timeout_seconds=timeout_seconds,
            )
            self.broker.park_client(result.session_id, client, target_cwd)
            self.broker.registry.record_turn(
                session_id=result.session_id,
                cwd=target_cwd,
                conversation_key=conversation_key,
                title=result.title,
                model=model,
                thought_level=thought_level,
                mode=mode,
            )
            payload = result.to_dict(include_thoughts=include_thoughts)
            payload["cwd"] = str(target_cwd)
            payload["warm_reused"] = was_warm
            return payload
        except ACPAuthRequiredError as exc:
            client.close()
            return {
                "ok": False,
                "error_type": "authentication_required",
                "error": str(exc),
                "remediation": (
                    "Run `agy acp --login` inside the server/container terminal, "
                    "or configure GEMINI_API_KEY / Google Cloud ADC."
                ),
            }
        except (ACPError, TimeoutError, FileNotFoundError, OSError, ValueError) as exc:
            client.close()
            return {"ok": False, "error": str(exc)}
        except Exception as exc:
            client.close()
            logger.exception("Unexpected Antigravity ACP error")
            return {"ok": False, "error": f"Unexpected ACP error: {exc}"}

    def get_status(self, *, cwd: str | None = None, check_session: bool = True) -> dict[str, Any]:
        """Inspect official `agy acp` binary, auth, and live model/mode capabilities."""
        try:
            target_cwd = self._resolve_cwd(cwd)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

        client = ACPClient(self.config)
        try:
            info = client.probe_status(cwd=target_cwd, check_session=check_session)
            info["cwd"] = str(target_cwd)
            info["permission_policy"] = self.config.permission_policy.value
            info["default_mode"] = self.config.default_mode
            info["sandbox"] = self.config.sandbox
            info["warm_sessions"] = self.broker.warm_session_ids()
            info["stored_sessions_count"] = len(self.broker.registry.list_all())
            return info
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            client.close()

    def manage_sessions(
        self,
        *,
        action: str = "list",
        session_id: str | None = None,
        cwd: str | None = None,
        include_remote: bool = False,
    ) -> dict[str, Any]:
        """List, inspect, or close local and remote Antigravity ACP sessions."""
        act = (action or "list").strip().lower()
        if act == "close":
            sid = (session_id or "").strip()
            if not sid:
                return {"ok": False, "error": "session_id is required when action='close'."}
            closed = self.broker.close_session(sid)
            return {"ok": True, "action": "close", "session_id": sid, "closed": closed}

        if act == "close_all":
            warm_closed = self.broker.close_all()
            cleared = self.broker.registry.clear()
            return {"ok": True, "action": "close_all", "warm_closed": warm_closed, "cleared": cleared}

        if act != "list":
            return {"ok": False, "error": f"Unknown action {action!r}; expected 'list', 'close', or 'close_all'."}

        warm_ids = set(self.broker.warm_session_ids())
        stored = [
            {
                "session_id": row.session_id,
                "cwd": row.cwd,
                "title": row.title,
                "turns": row.turns,
                "model": row.model,
                "mode": row.mode,
                "warm": row.session_id in warm_ids,
                "last_used_at": row.last_used_at,
            }
            for row in self.broker.registry.list_all()
        ]
        out: dict[str, Any] = {"ok": True, "action": "list", "sessions": stored, "warm_count": len(warm_ids)}
        if include_remote:
            try:
                target_cwd = self._resolve_cwd(cwd)
                client = ACPClient(self.config)
                try:
                    out["remote_sessions"] = client.list_remote_sessions(cwd=target_cwd)
                finally:
                    client.close()
            except Exception as exc:
                out["remote_error"] = str(exc)
        return out
