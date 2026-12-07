"""Configuration and official Antigravity ACP binary discovery."""

from __future__ import annotations

import os
import shlex
import shutil
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Iterable


class PermissionPolicy(str, Enum):
    """How client handles server-initiated `session/request_permission` prompts."""

    REJECT = "reject"
    ALLOW_READ_ONLY = "allow_read_only"
    ALLOW_WORKSPACE_EDITS = "allow_workspace_edits"
    ALLOW_ALL = "allow_all"

    @classmethod
    def parse(cls, value: str | None) -> "PermissionPolicy":
        raw = (value or cls.ALLOW_WORKSPACE_EDITS.value).strip().lower()
        for member in cls:
            if member.value == raw:
                return member
        valid = ", ".join(m.value for m in cls)
        raise ValueError(f"Invalid permission policy {value!r}; expected one of: {valid}")


_ALLOWED_ENV_KEYS = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "SHELL",
    "TERM",
    "COLORTERM",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TMPDIR",
    "TMP",
    "TEMP",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
    "XDG_CACHE_HOME",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "REQUESTS_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS",
    # Official Antigravity / Google auth environment variables
    "GEMINI_API_KEY",
    "GOOGLE_GEMINI_BASE_URL",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
    "GOOGLE_CLOUD_QUOTA_PROJECT",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "GOOGLE_GENAI_USE_ENTERPRISE",
    "AGY_ADC_AUTH",
    "GEMINI_HOME",
    # Windows essentials when running locally on Windows
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
)


def _split_paths(raw: str | None) -> tuple[Path, ...]:
    if not raw:
        return ()
    parts = [p.strip() for p in raw.split(os.pathsep) if p.strip()]
    return tuple(Path(p).expanduser().resolve() for p in parts)


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def resolve_official_agy_command(explicit: str | None = None) -> str:
    """Resolve the official unmodified Antigravity CLI (`agy`) or ACP server binary."""
    candidates: list[str] = []
    if explicit and explicit.strip():
        candidates.append(explicit.strip())
    env_cmd = os.environ.get("AGY_ACP_COMMAND", "").strip()
    if env_cmd:
        candidates.append(env_cmd)

    for candidate in candidates:
        p = Path(candidate).expanduser()
        if p.is_file():
            return str(p)
        found = shutil.which(candidate)
        if found:
            return found
        raise FileNotFoundError(f"Configured AGY ACP binary not found: {candidate!r}")

    for name in ("agy", "agy.exe", "agy_acp_server", "agy_acp_server.par"):
        found = shutil.which(name)
        if found:
            return found

    home = Path.home()
    well_known = (
        home / ".local" / "bin" / "agy",
        Path("/usr/local/bin/agy"),
        home / ".gemini" / "bin" / "agy",
        home / ".gemini" / "bin" / "agy.exe",
        home / "AppData" / "Local" / "agy" / "bin" / "agy.exe",
    )
    for path in well_known:
        if path.is_file():
            return str(path)

    raise FileNotFoundError(
        "Official Antigravity CLI (`agy`) was not found on PATH or standard install locations. "
        "Install on Linux with: curl -fsSL https://antigravity.google/cli/install.sh | bash"
    )


def _split_shell_args(raw: str) -> list[str]:
    parts = shlex.split(raw, posix=(os.name != "nt"))
    cleaned: list[str] = []
    for p in parts:
        if os.name == "nt" and len(p) >= 2 and p[0] == p[-1] and p[0] in ('"', "'"):
            cleaned.append(p[1:-1])
        else:
            cleaned.append(p)
    return cleaned


def resolve_acp_args(
    command: str,
    explicit_args: Iterable[str] | None = None,
    *,
    sandbox: bool = False,
    agent: str = "",
    add_dirs: Iterable[Path] = (),
    process_per_session: bool = False,
    disable_telemetry: bool = False,
    dangerously_skip_permissions: bool = False,
    log_file: str = "",
) -> tuple[str, ...]:
    """Build argv tail for the official `agy acp` (or `agy_acp_server`) binary."""
    if explicit_args is not None:
        base = list(explicit_args)
    else:
        env_args = os.environ.get("AGY_ACP_ARGS", "").strip()
        if env_args:
            base = _split_shell_args(env_args)
        else:
            exe_name = Path(command).name.lower()
            base = [] if "acp_server" in exe_name else ["acp"]

    if sandbox and "--sandbox" not in base:
        base.append("--sandbox")
    if agent and "--agent" not in base:
        base.extend(["--agent", agent])
    for d in add_dirs:
        base.extend(["--add-dir", str(d)])
    if process_per_session and "--process-per-session" not in base:
        base.append("--process-per-session")
    if disable_telemetry and "--disable-telemetry" not in base:
        base.append("--disable-telemetry")
    if dangerously_skip_permissions and "--dangerously-skip-permissions" not in base:
        base.append("--dangerously-skip-permissions")
    if log_file and "--log-file" not in base:
        base.extend(["--log-file", log_file])
    return tuple(base)


def build_clean_subprocess_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal environment allowlist so unrelated Hermes secrets do not leak."""
    env: dict[str, str] = {}
    for key in _ALLOWED_ENV_KEYS:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    if extra_env:
        env.update(extra_env)
    return env


@dataclass(frozen=True)
class BridgeConfig:
    """Runtime settings for driving Google's official `agy acp` server."""

    command: str | None = None
    args: tuple[str, ...] | None = None
    default_cwd: Path = field(default_factory=lambda: Path.cwd().resolve())
    allowed_roots: tuple[Path, ...] = ()
    default_mode: str = "default"
    default_model: str = ""
    default_thought_level: str = ""
    permission_policy: PermissionPolicy = PermissionPolicy.ALLOW_WORKSPACE_EDITS
    sandbox: bool = False
    agent: str = ""
    process_per_session: bool = False
    disable_telemetry: bool = False
    dangerously_skip_permissions: bool = False
    log_file: str = ""
    timeout_seconds: float = 600.0
    max_warm_sessions: int = 4
    session_idle_ttl_seconds: float = 900.0
    state_dir: Path = field(
        default_factory=lambda: Path(
            os.environ.get("AGY_ACP_STATE_DIR") or (Path.home() / ".cache" / "acp-agy-hermes")
        ).expanduser()
    )

    @classmethod
    def from_env(cls, overrides: dict | None = None) -> "BridgeConfig":
        ov = overrides or {}
        cwd_raw = ov.get("default_cwd") or os.environ.get("AGY_ACP_DEFAULT_CWD")
        default_cwd = Path(cwd_raw).expanduser().resolve() if cwd_raw else Path.cwd().resolve()

        roots_raw = ov.get("allowed_roots")
        if isinstance(roots_raw, (list, tuple)):
            allowed_roots = tuple(Path(r).expanduser().resolve() for r in roots_raw if str(r).strip())
        else:
            allowed_roots = _split_paths(os.environ.get("AGY_ACP_ALLOWED_ROOTS"))

        args_raw = ov.get("args")
        if isinstance(args_raw, (list, tuple)):
            args: tuple[str, ...] | None = tuple(str(a) for a in args_raw)
        elif isinstance(args_raw, str) and args_raw.strip():
            args = tuple(_split_shell_args(args_raw))
        else:
            args = None

        policy_raw = ov.get("permission_policy") or os.environ.get("AGY_ACP_PERMISSION_POLICY")
        state_dir_raw = ov.get("state_dir") or os.environ.get("AGY_ACP_STATE_DIR")

        return cls(
            command=ov.get("command") or os.environ.get("AGY_ACP_COMMAND") or None,
            args=args,
            default_cwd=default_cwd,
            allowed_roots=allowed_roots,
            default_mode=str(ov.get("default_mode") or os.environ.get("AGY_ACP_MODE") or "default").strip(),
            default_model=str(ov.get("default_model") or os.environ.get("AGY_ACP_MODEL") or "").strip(),
            default_thought_level=str(
                ov.get("default_thought_level") or os.environ.get("AGY_ACP_THOUGHT_LEVEL") or ""
            ).strip(),
            permission_policy=PermissionPolicy.parse(str(policy_raw) if policy_raw else None),
            sandbox=bool(ov["sandbox"]) if "sandbox" in ov else _parse_bool(os.environ.get("AGY_ACP_SANDBOX"), False),
            agent=str(ov.get("agent") or os.environ.get("AGY_ACP_AGENT") or "").strip(),
            process_per_session=(
                bool(ov["process_per_session"])
                if "process_per_session" in ov
                else _parse_bool(os.environ.get("AGY_ACP_PROCESS_PER_SESSION"), False)
            ),
            disable_telemetry=(
                bool(ov["disable_telemetry"])
                if "disable_telemetry" in ov
                else _parse_bool(os.environ.get("AGY_ACP_DISABLE_TELEMETRY"), False)
            ),
            dangerously_skip_permissions=(
                bool(ov["dangerously_skip_permissions"])
                if "dangerously_skip_permissions" in ov
                else _parse_bool(os.environ.get("AGY_ACP_DANGEROUSLY_SKIP_PERMISSIONS"), False)
            ),
            log_file=str(ov.get("log_file") or os.environ.get("AGY_ACP_LOG_FILE") or "").strip(),
            timeout_seconds=float(
                ov.get("timeout_seconds") or os.environ.get("AGY_ACP_TIMEOUT_SECONDS") or 600.0
            ),
            max_warm_sessions=int(
                ov.get("max_warm_sessions") or os.environ.get("AGY_ACP_MAX_WARM_SESSIONS") or 4
            ),
            session_idle_ttl_seconds=float(
                ov.get("session_idle_ttl_seconds") or os.environ.get("AGY_ACP_SESSION_IDLE_TTL_SECONDS") or 900.0
            ),
            state_dir=Path(state_dir_raw).expanduser()
            if state_dir_raw
            else Path.home() / ".cache" / "acp-agy-hermes",
        )
