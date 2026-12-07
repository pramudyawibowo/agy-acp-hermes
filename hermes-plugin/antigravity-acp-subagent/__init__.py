"""Hermes Agent directory plugin shim for official Google Antigravity ACP subagent."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

_PLUGIN_DIR = Path(__file__).resolve().parent


def _ensure_import_path() -> None:
    for candidate in (
        _PLUGIN_DIR / "_vendor",
        _PLUGIN_DIR.parents[1] / "src",
    ):
        if (candidate / "acp_agy_hermes").is_dir():
            s = str(candidate)
            if s not in sys.path:
                sys.path.insert(0, s)
            return


def register(ctx: Any) -> Any:
    _ensure_import_path()
    from acp_agy_hermes.hermes_plugin_entry import register as _register

    return _register(ctx, plugin_dir=_PLUGIN_DIR)
