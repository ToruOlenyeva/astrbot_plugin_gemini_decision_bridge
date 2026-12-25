"""Shared runtime registry anchored at process level so reloads stay synchronized."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .client import GeminiDecisionClient

_PROCESS_CLIENT_ATTR = "_astrbot_gemini_decision_bridge_runtime_client"
_RUNTIME_CLIENT: "GeminiDecisionClient | None" = None


def set_runtime_client(client: "GeminiDecisionClient | None") -> None:
    global _RUNTIME_CLIENT
    _RUNTIME_CLIENT = client
    if client is None:
        if hasattr(sys, _PROCESS_CLIENT_ATTR):
            delattr(sys, _PROCESS_CLIENT_ATTR)
    else:
        setattr(sys, _PROCESS_CLIENT_ATTR, client)


def get_runtime_client() -> "GeminiDecisionClient | None":
    if _RUNTIME_CLIENT is not None:
        return _RUNTIME_CLIENT
    return getattr(sys, _PROCESS_CLIENT_ATTR, None)


def clear_runtime_client(expected: "GeminiDecisionClient | None" = None) -> None:
    """Clear the active runtime client only if it matches expected (or expected is None)."""
    global _RUNTIME_CLIENT
    current = get_runtime_client()
    if expected is not None and current is not expected:
        return
    _RUNTIME_CLIENT = None
    if hasattr(sys, _PROCESS_CLIENT_ATTR):
        delattr(sys, _PROCESS_CLIENT_ATTR)
