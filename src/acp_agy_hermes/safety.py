"""Workspace-confined file safety and permission evaluation for ACP client callbacks."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from .config import PermissionPolicy

_SENSITIVE_NAMES = {
    ".env",
    ".env.local",
    ".env.production",
    ".env.development",
    "auth.json",
    "credentials.json",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    ".npmrc",
    ".pypirc",
    ".netrc",
}

_SENSITIVE_DIR_FRAGMENTS = (
    ".ssh",
    ".gnupg",
    ".aws",
    ".gemini",
    ".hermes",
)

_SENSITIVE_PREFIXES = (
    "/proc/",
    "/sys/",
    "/dev/",
)


def resolve_confined_path(raw_path: str, cwd: Path, allowed_roots: tuple[Path, ...] = ()) -> Path:
    """Resolve *raw_path* inside *cwd* or *allowed_roots*, rejecting path traversal."""
    if not raw_path or not raw_path.strip():
        raise ValueError("Path must be non-empty.")

    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        candidate = cwd / candidate
    resolved = candidate.resolve()

    roots = [cwd.resolve(), *(r.resolve() for r in allowed_roots)]
    for root in roots:
        try:
            resolved.relative_to(root)
            return resolved
        except ValueError:
            continue
    raise PermissionError(f"Path {str(resolved)!r} is outside allowed workspace roots: {[str(r) for r in roots]}")


def check_sensitive_path(path: Path) -> str | None:
    """Return a denial reason if *path* targets sensitive credentials or virtual OS files."""
    normalized = path.as_posix().lower()
    for prefix in _SENSITIVE_PREFIXES:
        if normalized.startswith(prefix):
            return f"Access to system path {str(path)!r} is blocked."

    name = path.name.lower()
    if name in _SENSITIVE_NAMES or re.match(r"^\.env\..+", name):
        return f"Access to sensitive file {path.name!r} is blocked."

    parts = {p.lower() for p in path.parts}
    for frag in _SENSITIVE_DIR_FRAGMENTS:
        if frag in parts:
            return f"Access inside protected directory {frag!r} is blocked."
    if ".git" in parts and name in {"config", "credentials"}:
        return "Access to git credential/config files is blocked."
    return None


def read_confined_text_file(
    raw_path: str,
    cwd: Path,
    allowed_roots: tuple[Path, ...] = (),
    *,
    line: int | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Safely implement ACP `fs/read_text_file` within workspace boundaries."""
    resolved = resolve_confined_path(raw_path, cwd, allowed_roots)
    if reason := check_sensitive_path(resolved):
        raise PermissionError(reason)
    if not resolved.is_file():
        raise FileNotFoundError(f"File not found: {resolved}")

    content = resolved.read_text(encoding="utf-8", errors="replace")
    if line is not None or limit is not None:
        lines = content.splitlines(keepends=True)
        start_idx = max(0, (int(line) - 1) if line is not None else 0)
        end_idx = start_idx + int(limit) if limit is not None else len(lines)
        content = "".join(lines[start_idx:end_idx])
    return {"content": content}


def write_confined_text_file(
    raw_path: str,
    content: str,
    cwd: Path,
    allowed_roots: tuple[Path, ...] = (),
) -> dict[str, Any]:
    """Safely implement ACP `fs/write_text_file` within workspace boundaries."""
    resolved = resolve_confined_path(raw_path, cwd, allowed_roots)
    if reason := check_sensitive_path(resolved):
        raise PermissionError(reason)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(content, encoding="utf-8")
    return {}


def _classify_tool_call(tool_call: dict[str, Any]) -> str:
    kind = str(tool_call.get("kind") or "").strip().lower()
    if kind in {"read", "search", "fetch", "think", "edit", "delete", "move", "execute"}:
        return kind
    title = str(tool_call.get("title") or "").lower()
    if any(tok in title for tok in ("read", "view", "list", "grep", "find", "search")):
        return "read"
    if any(tok in title for tok in ("write", "edit", "patch", "replace", "create")):
        return "edit"
    if any(tok in title for tok in ("run", "exec", "command", "shell", "bash")):
        return "execute"
    return "other"


def _pick_option(options: list[dict[str, Any]], preferred_kinds: tuple[str, ...]) -> str | None:
    for wanted in preferred_kinds:
        for opt in options:
            if str(opt.get("kind") or "").strip().lower() == wanted:
                opt_id = str(opt.get("optionId") or "").strip()
                if opt_id:
                    return opt_id
    return None


def _all_locations_inside_workspace(
    tool_call: dict[str, Any], cwd: Path, allowed_roots: tuple[Path, ...]
) -> bool:
    locations = tool_call.get("locations")
    if not isinstance(locations, list) or not locations:
        return True
    for loc in locations:
        if not isinstance(loc, dict):
            continue
        raw_path = str(loc.get("path") or "").strip()
        if not raw_path:
            continue
        try:
            resolved = resolve_confined_path(raw_path, cwd, allowed_roots)
            if check_sensitive_path(resolved):
                return False
        except (PermissionError, ValueError, OSError):
            return False
    return True


def evaluate_permission_request(
    params: dict[str, Any],
    *,
    policy: PermissionPolicy,
    cwd: Path,
    allowed_roots: tuple[Path, ...] = (),
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Evaluate ACP `session/request_permission` and return (rpc_result, audit_record)."""
    tool_call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
    options = params.get("options") if isinstance(params.get("options"), list) else []
    kind = _classify_tool_call(tool_call)
    title = str(tool_call.get("title") or kind or "tool_call")

    allow = False
    reason = ""
    if policy == PermissionPolicy.ALLOW_ALL:
        allow = True
        reason = "policy=allow_all"
    elif policy == PermissionPolicy.REJECT:
        allow = False
        reason = "policy=reject"
    elif policy == PermissionPolicy.ALLOW_READ_ONLY:
        if kind in {"read", "search", "think"} and _all_locations_inside_workspace(tool_call, cwd, allowed_roots):
            allow = True
            reason = "read_only_in_workspace"
        else:
            allow = False
            reason = f"blocked_by_allow_read_only({kind})"
    elif policy == PermissionPolicy.ALLOW_WORKSPACE_EDITS:
        if kind in {"read", "search", "think", "edit"} and _all_locations_inside_workspace(
            tool_call, cwd, allowed_roots
        ):
            allow = True
            reason = "workspace_read_or_edit"
        else:
            allow = False
            reason = f"blocked_by_allow_workspace_edits({kind})"

    if allow:
        opt_id = _pick_option(options, ("allow_once", "allow_always"))
        if opt_id:
            outcome: dict[str, Any] = {"outcome": "selected", "optionId": opt_id}
            decision = "allowed"
        else:
            outcome = {"outcome": "cancelled"}
            decision = "cancelled_no_allow_option"
    else:
        opt_id = _pick_option(options, ("reject_once", "reject_always"))
        if opt_id:
            outcome = {"outcome": "selected", "optionId": opt_id}
            decision = "denied"
        else:
            outcome = {"outcome": "cancelled"}
            decision = "cancelled"

    audit = {
        "title": title,
        "kind": kind,
        "decision": decision,
        "reason": reason,
    }
    return {"outcome": outcome}, audit
