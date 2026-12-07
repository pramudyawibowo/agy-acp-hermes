"""Official Google Antigravity ACP (Agent Client Protocol) bridge for Hermes Agent."""

from .acp_client import ACPClient, ACPError, ACPAuthRequiredError, ACPTurnResult
from .config import BridgeConfig, PermissionPolicy

__all__ = [
    "ACPAuthRequiredError",
    "ACPClient",
    "ACPError",
    "ACPTurnResult",
    "BridgeConfig",
    "PermissionPolicy",
]

__version__ = "0.1.0"
