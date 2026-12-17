import asyncio
from typing import Awaitable, Callable, TypeVar

from .audio_utils import AudioError

T = TypeVar("T")
_TRANSIENT = {429, 500, 502, 503, 504}


def _status(exc: Exception) -> int | None:
    return getattr(exc, "status_code", None)


def map_provider_error(exc: Exception) -> AudioError:
    s = _status(exc)
    if s in (400, 422):
        return AudioError("provider_rejected", "The speech provider rejected the request.", 422)
    if s in (401, 403):
        return AudioError("provider_auth", "Speech provider credentials are invalid.", 502)
    if s == 429:
        return AudioError("provider_rate_limited", "Speech provider is rate-limiting requests.", 503)
    return AudioError("provider_error", "Speech provider is unavailable.", 502)


async def call_with_retry(fn: Callable[[], Awaitable[T]], attempts: int = 3, timeout: float = 30.0) -> T:
    last: Exception | None = None
    for i in range(attempts):
        try:
            return await asyncio.wait_for(fn(), timeout=timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - provider SDK raises many types
            last = exc
            transient = _status(exc) in _TRANSIENT or isinstance(exc, (TimeoutError, OSError, asyncio.TimeoutError))
            if not transient or i == attempts - 1:
                break
            await asyncio.sleep(0.5 * (2 ** i))
    raise map_provider_error(last)  # type: ignore[arg-type]
