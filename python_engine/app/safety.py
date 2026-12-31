"""Runtime safety enforcement for GoldBot (paper-only, public endpoints only)."""

from __future__ import annotations

from urllib.parse import urlparse

from .config import (
    ALLOW_LIVE_TRADING,
    ALLOW_ORDER_PLACEMENT,
    ALLOW_PRIVATE_ENDPOINTS,
    ALLOWED_PUBLIC_HOSTS,
    TRADING_MODE,
)

# Forbidden path segments associated with private account or order endpoints.
_FORBIDDEN_PATH_TOKENS: tuple[str, ...] = (
    "/orders",
    "/positions",
    "/wallet",
    "/balances",
    "/fills",
    "/account",
    "/api_keys",
    "/withdraw",
    "/transfers",
    "/margin",
    "/subaccount",
)


class SafetyViolationError(RuntimeError):
    """Raised immediately whenever any code attempts to bypass paper-trading guards."""


def assert_paper_trading_invariants() -> None:
    """Assert that non-negotiable paper-only flags have never been altered."""
    if ALLOW_PRIVATE_ENDPOINTS is not False:
        raise SafetyViolationError("ALLOW_PRIVATE_ENDPOINTS must always be False.")
    if ALLOW_ORDER_PLACEMENT is not False:
        raise SafetyViolationError("ALLOW_ORDER_PLACEMENT must always be False.")
    if ALLOW_LIVE_TRADING is not False:
        raise SafetyViolationError("ALLOW_LIVE_TRADING must always be False.")
    if TRADING_MODE != "PAPER_ONLY":
        raise SafetyViolationError("TRADING_MODE must always be 'PAPER_ONLY'.")


def validate_public_delta_url(url: str) -> str:
    """Ensure outbound requests only reach allowlisted read-only Delta public endpoints."""
    assert_paper_trading_invariants()
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise SafetyViolationError(f"Only HTTPS public Delta URLs are allowed: {url}")
    if parsed.hostname not in ALLOWED_PUBLIC_HOSTS:
        raise SafetyViolationError(f"Disallowed host for market data request: {parsed.hostname}")
    lowered_path = parsed.path.lower()
    for token in _FORBIDDEN_PATH_TOKENS:
        if token in lowered_path:
            raise SafetyViolationError(f"Private/order endpoint blocked by safety guard: {parsed.path}")
    if not lowered_path.startswith("/v2/"):
        raise SafetyViolationError(f"Unexpected Delta API path: {parsed.path}")
    return url


def assert_no_order_placement(*_args: object, **_kwargs: object) -> None:
    """Explicit guard blocking any hypothetical live order submission call."""
    raise SafetyViolationError("Live order placement is permanently disabled in GoldBot (PAPER_ONLY).")
