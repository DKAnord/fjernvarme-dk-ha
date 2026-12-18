"""Common backend adapter protocol and shared exception hierarchy."""

from __future__ import annotations

from datetime import date
from typing import Any, Protocol, runtime_checkable


class BackendError(RuntimeError):
    """Base error for any utility backend transport or parsing failure."""


class BackendAuthError(BackendError):
    """Authentication or authorization failed (credentials/session rejected)."""


class BackendRateLimitError(BackendError):
    """Upstream utility API rate-limited requests (HTTP 429)."""


@runtime_checkable
class BackendAdapter(Protocol):
    """Minimal structural protocol implemented by async utility backend clients."""

    async def async_fetch(self, today: date, **kwargs: Any) -> dict[str, Any]:
        """Fetch normalised backend data for the given local date."""
        ...

    def discard_credentials(self) -> None:
        """Clear sensitive in-memory credentials and session material."""
        ...
