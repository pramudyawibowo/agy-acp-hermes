"""Official Google Antigravity ACP v1 JSON-RPC over stdio client."""

from __future__ import annotations

import json
import logging
import os
import queue
import signal
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import (
    BridgeConfig,
    PermissionPolicy,
    build_clean_subprocess_env,
    resolve_acp_args,
    resolve_official_agy_command,
)
from .safety import evaluate_permission_request, read_confined_text_file, write_confined_text_file

logger = logging.getLogger(__name__)

_ACP_AUTH_REQUIRED = -32000
_CLIENT_INFO = {
    "name": "acp-agy-hermes",
    "title": "Antigravity ACP Bridge for Hermes",
    "version": "0.1.0",
}


class ACPError(RuntimeError):
    """Error raised when the official Antigravity ACP server returns an error or exits unexpectedly."""

    def __init__(self, message: str, *, code: int | None = None, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


class ACPAuthRequiredError(ACPError):
    """Raised when `agy acp` requires authentication (JSON-RPC -32000)."""


@dataclass
class ACPToolCallRecord:
    tool_call_id: str
    title: str
    kind: str = ""
    status: str = ""
    locations: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ACPTurnResult:
    session_id: str
    text: str
    stop_reason: str = "end_turn"
    title: str = ""
    thoughts: str = ""
    tool_calls: list[ACPToolCallRecord] = field(default_factory=list)
    plan: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    context_usage: dict[str, Any] = field(default_factory=dict)
    permission_events: list[dict[str, Any]] = field(default_factory=list)
    config_options: list[dict[str, Any]] = field(default_factory=list)
    tier: dict[str, Any] | None = None
    resumed: bool = False
    duration_ms: int = 0

    def to_dict(self, *, include_thoughts: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": True,
            "session_id": self.session_id,
            "resumed": self.resumed,
            "title": self.title,
            "stop_reason": self.stop_reason,
            "text": self.text,
            "tool_calls": [
                {
                    "tool_call_id": tc.tool_call_id,
                    "title": tc.title,
                    "kind": tc.kind,
                    "status": tc.status,
                    "locations": tc.locations,
                }
                for tc in self.tool_calls
            ],
            "plan": self.plan,
            "usage": self.usage,
            "context_usage": self.context_usage,
            "permission_events": self.permission_events,
            "duration_ms": self.duration_ms,
        }
        if self.tier:
            payload["tier"] = self.tier
        if include_thoughts and self.thoughts:
            payload["thoughts"] = self.thoughts
        return payload


def _jsonrpc_result(msg_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _jsonrpc_error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _extract_config_options_summary(config_options: list[dict[str, Any]]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for opt in config_options:
        if not isinstance(opt, dict):
            continue
        cid = str(opt.get("id") or "").strip()
        if not cid:
            continue
        options = []
        for item in opt.get("options") or []:
            if isinstance(item, dict):
                options.append(
                    {
                        "value": item.get("value"),
                        "name": item.get("name") or item.get("label") or item.get("value"),
                        **({"description": item["description"]} if item.get("description") else {}),
                    }
                )
        summary[cid] = {
            "name": opt.get("name") or cid,
            "current_value": opt.get("currentValue"),
            "options": options,
        }
    return summary


class ACPClient:
    """Thread-safe JSON-RPC stdio client for Google's unmodified `agy acp` server."""

    def __init__(self, config: BridgeConfig | None = None) -> None:
        self.config = config or BridgeConfig.from_env()
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[str] | None = None
        self._stdout_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._stderr_lines: deque[str] = deque(maxlen=200)
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._next_id = 0
        self._initialized: dict[str, Any] | None = None
        self._active_cwd: Path = self.config.default_cwd
        self._active_session_id: str | None = None
        self._active_session_meta: dict[str, Any] = {}

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def active_session_id(self) -> str | None:
        return self._active_session_id

    @property
    def initialized_info(self) -> dict[str, Any] | None:
        return self._initialized

    def __enter__(self) -> "ACPClient":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def _spawn(self, cwd: Path, add_dirs: tuple[Path, ...] = ()) -> None:
        if self.is_running:
            return
        command = resolve_official_agy_command(self.config.command)
        args = resolve_acp_args(
            command,
            self.config.args,
            sandbox=self.config.sandbox,
            agent=self.config.agent,
            add_dirs=add_dirs,
            process_per_session=self.config.process_per_session,
            disable_telemetry=self.config.disable_telemetry,
            dangerously_skip_permissions=self.config.dangerously_skip_permissions,
            log_file=self.config.log_file,
        )
        env = build_clean_subprocess_env()
        self._stdout_queue = queue.Queue()
        self._stderr_lines = deque(maxlen=200)
        self._active_cwd = cwd

        logger.debug("Launching official Antigravity ACP server: %s %s (cwd=%s)", command, args, cwd)
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "cwd": str(cwd),
            "env": env,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if os.name != "nt":
            popen_kwargs["start_new_session"] = True
        self._proc = subprocess.Popen([command, *args], **popen_kwargs)
        self._reader_thread = threading.Thread(target=self._read_stdout_loop, daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr_loop, daemon=True)
        self._reader_thread.start()
        self._stderr_thread.start()

    def _read_stdout_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            self._stdout_queue.put(None)
            return
        try:
            for line in proc.stdout:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    msg = json.loads(stripped)
                    if isinstance(msg, dict):
                        self._stdout_queue.put(msg)
                except json.JSONDecodeError:
                    logger.debug("Non-JSON line from agy acp stdout: %s", stripped[:300])
        except Exception as exc:
            logger.debug("ACP stdout reader exited: %s", exc)
        finally:
            self._stdout_queue.put(None)

    def _read_stderr_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                stripped = line.rstrip("\r\n")
                if stripped:
                    self._stderr_lines.append(stripped)
        except Exception:
            pass

    def _stderr_tail(self) -> str:
        return "\n".join(self._stderr_lines).strip()

    def _write_message(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise ACPError(f"Antigravity ACP process is not running. {self._stderr_tail()}".strip())
        try:
            proc.stdin.write(json.dumps(payload) + "\n")
            proc.stdin.flush()
        except OSError as exc:
            raise ACPError(f"Failed writing to Antigravity ACP stdin: {exc}") from exc

    def _handle_server_request(
        self,
        msg: dict[str, Any],
        *,
        cwd: Path,
        permission_policy: PermissionPolicy,
        permission_events: list[dict[str, Any]],
    ) -> None:
        msg_id = msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        if method == "session/request_permission":
            result, audit = evaluate_permission_request(
                params,
                policy=permission_policy,
                cwd=cwd,
                allowed_roots=self.config.allowed_roots,
            )
            permission_events.append(audit)
            self._write_message(_jsonrpc_result(msg_id, result))
            return

        if method == "fs/read_text_file":
            try:
                res = read_confined_text_file(
                    str(params.get("path") or ""),
                    cwd,
                    self.config.allowed_roots,
                    line=params.get("line"),
                    limit=params.get("limit"),
                )
                self._write_message(_jsonrpc_result(msg_id, res))
            except Exception as exc:
                self._write_message(_jsonrpc_error(msg_id, -32602, str(exc)))
            return

        if method == "fs/write_text_file":
            try:
                res = write_confined_text_file(
                    str(params.get("path") or ""),
                    str(params.get("content") or ""),
                    cwd,
                    self.config.allowed_roots,
                )
                self._write_message(_jsonrpc_result(msg_id, res))
            except Exception as exc:
                self._write_message(_jsonrpc_error(msg_id, -32602, str(exc)))
            return

        if "elicit" in method:
            self._write_message(_jsonrpc_result(msg_id, {"action": "decline"}))
            return

        self._write_message(
            _jsonrpc_error(msg_id, -32601, f"Method '{method}' is not enabled in headless ACP bridge.")
        )

    def _request(
        self,
        method: str,
        params: dict[str, Any],
        *,
        timeout_seconds: float | None = None,
        cwd: Path | None = None,
        permission_policy: PermissionPolicy | None = None,
        on_update: Callable[[dict[str, Any]], None] | None = None,
        permission_events: list[dict[str, Any]] | None = None,
    ) -> Any:
        effective_timeout = timeout_seconds if timeout_seconds is not None else self.config.timeout_seconds
        effective_cwd = cwd or self._active_cwd
        effective_policy = permission_policy or self.config.permission_policy
        perm_log = permission_events if permission_events is not None else []

        self._next_id += 1
        req_id = self._next_id
        self._write_message({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})

        deadline = time.monotonic() + effective_timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if method == "session/prompt" and params.get("sessionId"):
                    try:
                        self._write_message(
                            {
                                "jsonrpc": "2.0",
                                "method": "session/cancel",
                                "params": {"sessionId": params["sessionId"]},
                            }
                        )
                    except ACPError:
                        pass
                raise TimeoutError(f"Timed out after {effective_timeout:.1f}s waiting for ACP '{method}'.")

            try:
                msg = self._stdout_queue.get(timeout=min(remaining, 1.0))
            except queue.Empty:
                if self._proc is not None and self._proc.poll() is not None:
                    tail = self._stderr_tail()
                    raise ACPError(
                        f"Antigravity ACP server exited unexpectedly (code {self._proc.returncode})"
                        + (f": {tail}" if tail else "")
                    )
                continue

            if msg is None:
                code = self._proc.returncode if self._proc else None
                tail = self._stderr_tail()
                raise ACPError(
                    f"Antigravity ACP server closed stdout (exit={code})" + (f": {tail}" if tail else "")
                )

            if msg.get("id") == req_id and ("result" in msg or "error" in msg):
                if "error" in msg and msg["error"] is not None:
                    err = msg["error"]
                    err_code = err.get("code") if isinstance(err, dict) else None
                    err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                    err_data = err.get("data") if isinstance(err, dict) else None
                    if err_code == _ACP_AUTH_REQUIRED or "authentication required" in err_msg.lower():
                        raise ACPAuthRequiredError(
                            f"Antigravity ACP authentication required: {err_msg}. "
                            "Authenticate with `agy acp --login`, or set GEMINI_API_KEY / ADC.",
                            code=err_code,
                            data=err_data,
                        )
                    raise ACPError(f"ACP '{method}' failed ({err_code}): {err_msg}", code=err_code, data=err_data)
                return msg.get("result")

            if isinstance(msg.get("method"), str):
                if "id" in msg and msg["id"] is not None:
                    self._handle_server_request(
                        msg,
                        cwd=effective_cwd,
                        permission_policy=effective_policy,
                        permission_events=perm_log,
                    )
                elif msg["method"] == "session/update" and on_update is not None:
                    update = (msg.get("params") or {}).get("update")
                    if isinstance(update, dict):
                        on_update(update)

    def ensure_initialized(self, *, cwd: Path | None = None, timeout_seconds: float = 20.0) -> dict[str, Any]:
        """Ensure the `agy acp` subprocess is started and ACP `initialize` completed."""
        with self._lock:
            target_cwd = (cwd or self.config.default_cwd).resolve()
            if not self.is_running:
                self._initialized = None
                self._active_session_id = None
                self._spawn(target_cwd, add_dirs=self.config.allowed_roots)
            if self._initialized is None:
                self._initialized = self._request(
                    "initialize",
                    {
                        "protocolVersion": 1,
                        "clientCapabilities": {
                            "fs": {"readTextFile": True, "writeTextFile": True},
                            "terminal": False,
                        },
                        "clientInfo": _CLIENT_INFO,
                    },
                    timeout_seconds=timeout_seconds,
                    cwd=target_cwd,
                )
            return self._initialized

    def probe_status(self, *, cwd: Path | None = None, check_session: bool = True) -> dict[str, Any]:
        """Inspect binary, ACP initialize capabilities, auth status, and available models/modes."""
        with self._lock:
            target_cwd = (cwd or self.config.default_cwd).resolve()
            command = resolve_official_agy_command(self.config.command)
            init_result = self.ensure_initialized(cwd=target_cwd, timeout_seconds=20.0)

            status: dict[str, Any] = {
                "ok": True,
                "command": command,
                "protocol_version": init_result.get("protocolVersion"),
                "agent_info": init_result.get("agentInfo") or {},
                "auth_methods": init_result.get("authMethods") or [],
                "capabilities": init_result.get("agentCapabilities") or {},
                "authenticated": None,
                "models": [],
                "modes": [],
                "config_options": {},
                "tier": None,
            }

            if check_session:
                try:
                    session = self._request(
                        "session/new",
                        {"cwd": str(target_cwd), "mcpServers": []},
                        timeout_seconds=25.0,
                        cwd=target_cwd,
                    )
                    sid = str((session or {}).get("sessionId") or "")
                    status["authenticated"] = True
                    status["models"] = ((session or {}).get("models") or {}).get("availableModels") or []
                    status["current_model_id"] = ((session or {}).get("models") or {}).get("currentModelId")
                    status["modes"] = ((session or {}).get("modes") or {}).get("availableModes") or []
                    status["current_mode_id"] = ((session or {}).get("modes") or {}).get("currentModeId")
                    status["config_options"] = _extract_config_options_summary(
                        (session or {}).get("configOptions") or []
                    )
                    meta_agy = ((session or {}).get("_meta") or {}).get("antigravity") or {}
                    status["tier"] = meta_agy.get("tier")
                    if sid:
                        try:
                            self._request("session/close", {"sessionId": sid}, timeout_seconds=10.0)
                        except Exception:
                            pass
                except ACPAuthRequiredError as exc:
                    status["authenticated"] = False
                    status["auth_error"] = str(exc)
            return status

    def list_remote_sessions(self, *, cwd: Path | None = None, timeout_seconds: float = 20.0) -> list[dict[str, Any]]:
        """Query `session/list` on the official ACP server."""
        with self._lock:
            target_cwd = (cwd or self.config.default_cwd).resolve()
            self.ensure_initialized(cwd=target_cwd)
            result = self._request(
                "session/list",
                {"cwd": str(target_cwd)},
                timeout_seconds=timeout_seconds,
                cwd=target_cwd,
            )
            sessions = (result or {}).get("sessions")
            return list(sessions) if isinstance(sessions, list) else []

    def _apply_config_option(
        self,
        session_id: str,
        session_meta: dict[str, Any],
        config_id: str,
        value: str,
        timeout_seconds: float = 15.0,
    ) -> list[dict[str, Any]] | None:
        if not value:
            return None
        options = session_meta.get("configOptions") or []
        matching = next((o for o in options if isinstance(o, dict) and o.get("id") == config_id), None)

        if matching is not None:
            valid_values = {
                str(opt.get("value"))
                for opt in (matching.get("options") or [])
                if isinstance(opt, dict) and opt.get("value") is not None
            }
            if valid_values and value not in valid_values:
                matching = None

        if matching is not None or not options:
            try:
                res = self._request(
                    "session/set_config_option",
                    {"sessionId": session_id, "configId": config_id, "value": value},
                    timeout_seconds=timeout_seconds,
                )
                updated = (res or {}).get("configOptions")
                if isinstance(updated, list):
                    session_meta["configOptions"] = updated
                    return updated
                return None
            except ACPError as exc:
                if exc.code != -32601:
                    raise

        if config_id == "model":
            self._request(
                "session/set_model",
                {"sessionId": session_id, "modelId": value},
                timeout_seconds=timeout_seconds,
            )
        elif config_id == "mode":
            self._request(
                "session/set_mode",
                {"sessionId": session_id, "modeId": value},
                timeout_seconds=timeout_seconds,
            )
        return None

    def open_or_resume_session(
        self,
        *,
        cwd: Path | None = None,
        session_id: str | None = None,
        replay_history: bool = False,
        model: str = "",
        thought_level: str = "",
        mode: str = "",
    ) -> tuple[str, dict[str, Any], bool]:
        """Open a new ACP session or resume/load an existing Antigravity sessionId."""
        with self._lock:
            target_cwd = (cwd or self.config.default_cwd).resolve()
            self.ensure_initialized(cwd=target_cwd)

            resumed = False
            if session_id and self._active_session_id == session_id and self._active_cwd == target_cwd:
                resumed = True
                session_meta = dict(self._active_session_meta)
            elif session_id:
                method = "session/load" if replay_history else "session/resume"
                try:
                    res = self._request(
                        method,
                        {"sessionId": session_id, "cwd": str(target_cwd), "mcpServers": []},
                        timeout_seconds=30.0,
                        cwd=target_cwd,
                    )
                    session_meta = dict(res or {})
                    session_meta.setdefault("sessionId", session_id)
                    resumed = True
                except ACPError as exc:
                    if method == "session/resume":
                        res = self._request(
                            "session/load",
                            {"sessionId": session_id, "cwd": str(target_cwd), "mcpServers": []},
                            timeout_seconds=30.0,
                            cwd=target_cwd,
                        )
                        session_meta = dict(res or {})
                        session_meta.setdefault("sessionId", session_id)
                        resumed = True
                    else:
                        raise exc
            else:
                res = self._request(
                    "session/new",
                    {"cwd": str(target_cwd), "mcpServers": []},
                    timeout_seconds=30.0,
                    cwd=target_cwd,
                )
                session_meta = dict(res or {})

            sid = str(session_meta.get("sessionId") or session_id or "").strip()
            if not sid:
                raise ACPError("Antigravity ACP server did not return a sessionId.")

            self._active_session_id = sid
            self._active_cwd = target_cwd
            self._active_session_meta = session_meta

            effective_model = model.strip() or self.config.default_model
            effective_thought = thought_level.strip() or self.config.default_thought_level
            effective_mode = mode.strip() or self.config.default_mode

            for cfg_id, cfg_val in (
                ("model", effective_model),
                ("thought_level", effective_thought),
                ("mode", effective_mode),
            ):
                if cfg_val:
                    try:
                        self._apply_config_option(sid, self._active_session_meta, cfg_id, cfg_val)
                    except ACPError as exc:
                        logger.warning("Failed setting %s=%r on ACP session %s: %s", cfg_id, cfg_val, sid, exc)

            return sid, dict(self._active_session_meta), resumed

    def run_turn(
        self,
        prompt: str,
        *,
        cwd: Path | None = None,
        session_id: str | None = None,
        model: str = "",
        thought_level: str = "",
        mode: str = "",
        permission_policy: PermissionPolicy | None = None,
        timeout_seconds: float | None = None,
    ) -> ACPTurnResult:
        """Send a prompt turn to the unmodified official Antigravity ACP harness."""
        if not prompt or not prompt.strip():
            raise ValueError("Prompt must be non-empty.")

        started = time.monotonic()
        with self._lock:
            target_cwd = (cwd or self.config.default_cwd).resolve()
            sid, session_meta, resumed = self.open_or_resume_session(
                cwd=target_cwd,
                session_id=session_id,
                model=model,
                thought_level=thought_level,
                mode=mode,
            )

            text_parts: list[str] = []
            thought_parts: list[str] = []
            tool_calls: dict[str, ACPToolCallRecord] = {}
            tool_order: list[str] = []
            plan_entries: list[dict[str, Any]] = []
            context_usage: dict[str, Any] = {}
            title_box = [""]
            permission_events: list[dict[str, Any]] = []

            def _on_update(update: dict[str, Any]) -> None:
                kind = str(update.get("sessionUpdate") or "").strip()
                if kind == "agent_message_chunk":
                    content = update.get("content") or {}
                    if isinstance(content, dict) and content.get("text"):
                        text_parts.append(str(content["text"]))
                elif kind == "agent_thought_chunk":
                    content = update.get("content") or {}
                    if isinstance(content, dict) and content.get("text"):
                        thought_parts.append(str(content["text"]))
                elif kind == "session_info_update":
                    if update.get("title"):
                        title_box[0] = str(update["title"])
                elif kind in {"tool_call", "tool_call_update"}:
                    tc_id = str(update.get("toolCallId") or f"tc-{len(tool_order) + 1}")
                    rec = tool_calls.get(tc_id)
                    if rec is None:
                        rec = ACPToolCallRecord(
                            tool_call_id=tc_id,
                            title=str(update.get("title") or tc_id),
                            kind=str(update.get("kind") or ""),
                            status=str(update.get("status") or ""),
                            locations=list(update.get("locations") or [])
                            if isinstance(update.get("locations"), list)
                            else [],
                        )
                        tool_calls[tc_id] = rec
                        tool_order.append(tc_id)
                    else:
                        if update.get("title"):
                            rec.title = str(update["title"])
                        if update.get("kind"):
                            rec.kind = str(update["kind"])
                        if update.get("status"):
                            rec.status = str(update["status"])
                        if isinstance(update.get("locations"), list):
                            rec.locations = list(update["locations"])
                elif kind == "plan":
                    entries = update.get("entries")
                    if isinstance(entries, list):
                        plan_entries[:] = [e for e in entries if isinstance(e, dict)]
                elif kind == "usage_update":
                    context_usage.update({k: v for k, v in update.items() if k != "sessionUpdate"})
                elif kind == "config_option_update":
                    if isinstance(update.get("configOptions"), list):
                        session_meta["configOptions"] = update["configOptions"]

            result = (
                self._request(
                    "session/prompt",
                    {"sessionId": sid, "prompt": [{"type": "text", "text": prompt}]},
                    timeout_seconds=timeout_seconds,
                    cwd=target_cwd,
                    permission_policy=permission_policy,
                    on_update=_on_update,
                    permission_events=permission_events,
                )
                or {}
            )

            meta_agy = ((session_meta.get("_meta") or {}).get("antigravity") or {})
            return ACPTurnResult(
                session_id=sid,
                text="".join(text_parts).strip(),
                stop_reason=str(result.get("stopReason") or "end_turn"),
                title=title_box[0],
                thoughts="".join(thought_parts).strip(),
                tool_calls=[tool_calls[k] for k in tool_order],
                plan=plan_entries,
                usage=dict(result.get("usage") or {}),
                context_usage=context_usage,
                permission_events=permission_events,
                config_options=list(session_meta.get("configOptions") or []),
                tier=meta_agy.get("tier"),
                resumed=resumed,
                duration_ms=int((time.monotonic() - started) * 1000),
            )

    def close_session(self, session_id: str | None = None) -> None:
        with self._lock:
            sid = session_id or self._active_session_id
            if sid and self.is_running:
                try:
                    self._request("session/close", {"sessionId": sid}, timeout_seconds=5.0)
                except Exception:
                    pass
            if sid == self._active_session_id:
                self._active_session_id = None
                self._active_session_meta = {}

    def close(self) -> None:
        with self._lock:
            proc = self._proc
            if proc is None:
                return
            reader = self._reader_thread
            stderr_thread = self._stderr_thread
            try:
                if self._active_session_id and proc.poll() is None:
                    try:
                        self._request(
                            "session/close",
                            {"sessionId": self._active_session_id},
                            timeout_seconds=3.0,
                        )
                    except Exception:
                        pass
                if proc.stdin and not proc.stdin.closed:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
                # Allow `agy acp` to observe stdin EOF and cleanly shut down its children
                if proc.poll() is None:
                    try:
                        proc.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        if os.name != "nt":
                            try:
                                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                            except OSError:
                                proc.terminate()
                        else:
                            proc.terminate()
                        try:
                            proc.wait(timeout=3.0)
                        except subprocess.TimeoutExpired:
                            if os.name != "nt":
                                try:
                                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                                except OSError:
                                    proc.kill()
                            else:
                                proc.kill()
                            proc.wait(timeout=2.0)
            finally:
                self._proc = None
                self._initialized = None
                self._active_session_id = None
                self._active_session_meta = {}
                for stream in (proc.stdout, proc.stderr):
                    if stream and not stream.closed:
                        try:
                            stream.close()
                        except OSError:
                            pass
                for thread in (reader, stderr_thread):
                    if thread is not None and thread.is_alive():
                        thread.join(timeout=1.0)
                self._reader_thread = None
                self._stderr_thread = None
