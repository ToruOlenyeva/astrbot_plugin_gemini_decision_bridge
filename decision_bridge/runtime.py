"""Shared runtime registry so provider instances track live plugin settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .client import GeminiDecisionClient

_RUNTIME_CLIENT: "GeminiDecisionClient | None" = None


def set_runtime_client(client: "GeminiDecisionClient | None") -> None:
    global _RUNTIME_CLIENT
    _RUNTIME_CLIENT = client


def get_runtime_client() -> "GeminiDecisionClient | None":
    return _RUNTIME_CLIENT
