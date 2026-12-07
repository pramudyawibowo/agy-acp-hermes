"""Persistent Antigravity session mapping and bounded warm ACP process broker."""

from __future__ import annotations

import atexit
import json
import os
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .acp_client import ACPClient
from .config import BridgeConfig


@dataclass
class StoredSession:
    session_id: str
    cwd: str
    conversation_key: str = ""
    title: str = ""
    model: str = ""
    thought_level: str = ""
    mode: str = ""
    turns: int = 0
    created_at: float = 0.0
    last_used_at: float = 0.0


class SessionRegistry:
    """Atomic JSON persistence mapping Hermes conversation keys to Antigravity session IDs."""

    def __init__(self, state_file: Path) -> None:
        self.state_file = state_file
        self._lock = threading.RLock()

    def _read_unsafe(self) -> dict[str, Any]:
        if not self.state_file.exists():
            return {"sessions": {}, "conversations": {}}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("sessions", {})
                data.setdefault("conversations", {})
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {"sessions": {}, "conversations": {}}

    def _write_unsafe(self, data: dict[str, Any]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.state_file)

    def record_turn(
        self,
        *,
        session_id: str,
        cwd: Path,
        conversation_key: str = "",
        title: str = "",
        model: str = "",
        thought_level: str = "",
        mode: str = "",
    ) -> StoredSession:
        now = time.time()
        with self._lock:
            data = self._read_unsafe()
            existing = data["sessions"].get(session_id) or {}
            rec = StoredSession(
                session_id=session_id,
                cwd=str(cwd),
                conversation_key=conversation_key or existing.get("conversation_key", ""),
                title=title or existing.get("title", ""),
                model=model or existing.get("model", ""),
                thought_level=thought_level or existing.get("thought_level", ""),
                mode=mode or existing.get("mode", ""),
                turns=int(existing.get("turns", 0)) + 1,
                created_at=float(existing.get("created_at") or now),
                last_used_at=now,
            )
            data["sessions"][session_id] = asdict(rec)
            if conversation_key:
                data["conversations"][conversation_key] = session_id
            self._write_unsafe(data)
            return rec

    def resolve_for_conversation(self, conversation_key: str) -> StoredSession | None:
        if not conversation_key:
            return None
        with self._lock:
            data = self._read_unsafe()
            sid = data["conversations"].get(conversation_key)
            if not sid:
                return None
            raw = data["sessions"].get(sid)
            return StoredSession(**raw) if isinstance(raw, dict) else None

    def get(self, session_id: str) -> StoredSession | None:
        with self._lock:
            data = self._read_unsafe()
            raw = data["sessions"].get(session_id)
            return StoredSession(**raw) if isinstance(raw, dict) else None

    def list_all(self) -> list[StoredSession]:
        with self._lock:
            data = self._read_unsafe()
            rows = [
                StoredSession(**raw)
                for raw in data["sessions"].values()
                if isinstance(raw, dict) and raw.get("session_id")
            ]
            rows.sort(key=lambda r: r.last_used_at, reverse=True)
            return rows

    def remove(self, session_id: str) -> bool:
        with self._lock:
            data = self._read_unsafe()
            existed = session_id in data["sessions"]
            data["sessions"].pop(session_id, None)
            stale_keys = [k for k, v in data["conversations"].items() if v == session_id]
            for k in stale_keys:
                data["conversations"].pop(k, None)
            if existed or stale_keys:
                self._write_unsafe(data)
            return existed

    def clear(self) -> int:
        with self._lock:
            data = self._read_unsafe()
            count = len(data["sessions"])
            self._write_unsafe({"sessions": {}, "conversations": {}})
            return count


@dataclass
class _WarmWorker:
    client: ACPClient
    cwd: Path
    last_used_monotonic: float


class SessionBroker:
    """Manages warm official `agy acp` workers and persistent conversation mappings."""

    def __init__(self, config: BridgeConfig | None = None, *, client_factory: type[ACPClient] = ACPClient) -> None:
        self.config = config or BridgeConfig.from_env()
        self._client_factory = client_factory
        self.registry = SessionRegistry(self.config.state_dir / "sessions.json")
        self._lock = threading.RLock()
        self._workers: dict[str, _WarmWorker] = {}
        atexit.register(self.close_all)

    def _evict_expired_unsafe(self) -> None:
        now = time.monotonic()
        ttl = self.config.session_idle_ttl_seconds
        expired = [
            sid
            for sid, worker in self._workers.items()
            if not worker.client.is_running or (ttl > 0 and (now - worker.last_used_monotonic) > ttl)
        ]
        for sid in expired:
            worker = self._workers.pop(sid)
            worker.client.close()

        max_workers = max(1, self.config.max_warm_sessions)
        if len(self._workers) >= max_workers:
            ordered = sorted(self._workers.items(), key=lambda item: item[1].last_used_monotonic)
            while len(self._workers) >= max_workers and ordered:
                sid, worker = ordered.pop(0)
                self._workers.pop(sid, None)
                worker.client.close()

    def acquire_client(self, *, session_id: str | None, cwd: Path) -> tuple[ACPClient, bool]:
        """Return an initialized/warm ACPClient if available, else create a new one."""
        resolved_cwd = cwd.resolve()
        with self._lock:
            self._evict_expired_unsafe()
            if session_id and session_id in self._workers:
                worker = self._workers.pop(session_id)
                if worker.client.is_running and worker.cwd == resolved_cwd:
                    return worker.client, True
                worker.client.close()
        return self._client_factory(self.config), False

    def park_client(self, session_id: str, client: ACPClient, cwd: Path) -> None:
        if not client.is_running:
            client.close()
            return
        with self._lock:
            self._evict_expired_unsafe()
            existing = self._workers.pop(session_id, None)
            if existing is not None and existing.client is not client:
                existing.client.close()
            self._workers[session_id] = _WarmWorker(
                client=client,
                cwd=cwd.resolve(),
                last_used_monotonic=time.monotonic(),
            )

    def warm_session_ids(self) -> list[str]:
        with self._lock:
            self._evict_expired_unsafe()
            return list(self._workers.keys())

    def close_session(self, session_id: str) -> bool:
        removed_worker = False
        with self._lock:
            worker = self._workers.pop(session_id, None)
            if worker is not None:
                removed_worker = True
                worker.client.close_session(session_id)
                worker.client.close()
        removed_reg = self.registry.remove(session_id)
        return removed_worker or removed_reg

    def close_conversation(self, conversation_key: str) -> bool:
        stored = self.registry.resolve_for_conversation(conversation_key)
        if stored is None:
            return False
        return self.close_session(stored.session_id)

    def close_all(self) -> int:
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for worker in workers:
            try:
                worker.client.close()
            except Exception:
                pass
        return len(workers)
