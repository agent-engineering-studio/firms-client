"""Opt-in retries for rate limits, server errors and dropped connections.

Retries stay off unless you pass a policy: a client that already retries (a
transport with retries, a proxy) keeps full control. They matter once
something other than a person calls FIRMS, an agent or a loop over many
windows: a MAP_KEY allows 5,000 transactions per 10 minutes, and FIRMS
answers 429 or 5xx when it is busy.

The policy is :class:`limen_common.http.RetryPolicy`, the one every Limen
library shares: ``retries`` tries after the first, the wait doubling from
``backoff_s`` up to ``max_backoff_s``, a ``Retry-After`` in seconds honoured
within the same cap; retried are a transport error (timeout, refused or
dropped connection) and the statuses in ``statuses`` (429, 500, 502, 503,
504). The last try behaves as if there were no policy: its response or error
is what you get. Every fetch of this library takes one as ``retry=``,
streamed downloads included.

:class:`RetryPolicy` here is the name of firms-client 0.12, kept for one
minor release: it is that class, and still takes ``attempts`` and
``transport_errors``, with a :class:`DeprecationWarning`.
"""

from __future__ import annotations

import asyncio
import contextlib
import warnings
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx
from limen_common.http import DEFAULT_STATUSES
from limen_common.http import RetryPolicy as CommonRetryPolicy

#: Replaced in tests, so that they do not wait.
_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

_MOVED = (
    "firms_client.RetryPolicy is limen_common.http.RetryPolicy since 0.13 and goes in 0.14: "
    "use limen_common.http.RetryPolicy(retries=...)"
)


@dataclass(frozen=True, slots=True, init=False)
class RetryPolicy(CommonRetryPolicy):
    """:class:`limen_common.http.RetryPolicy` under its 0.12 name.

    .. deprecated:: 0.13
       Use :class:`limen_common.http.RetryPolicy`; this alias goes in 0.14.
       ``attempts`` (the first try included) is ``retries + 1``;
       ``transport_errors=False`` (transport errors not retried) has no
       equivalent there and goes with it. Without arguments it is the shared
       default: 3 retries, so 4 tries (0.12: 3 tries).
    """

    transport_errors: bool = True

    def __init__(
        self,
        attempts: int | None = None,
        backoff_s: float = 1.0,
        max_backoff_s: float = 30.0,
        statuses: frozenset[int] = DEFAULT_STATUSES,
        transport_errors: bool = True,
        *,
        retries: int | None = None,
    ) -> None:
        warnings.warn(_MOVED, DeprecationWarning, stacklevel=2)
        if attempts is not None:
            if retries is not None:
                raise TypeError("pass retries or attempts, not both")
            if attempts < 1:
                raise ValueError("attempts must be at least 1")
            retries = attempts - 1
        object.__setattr__(self, "retries", 3 if retries is None else retries)
        object.__setattr__(self, "backoff_s", backoff_s)
        object.__setattr__(self, "max_backoff_s", max_backoff_s)
        object.__setattr__(self, "statuses", statuses)
        object.__setattr__(self, "transport_errors", transport_errors)
        CommonRetryPolicy.__post_init__(self)

    @property
    def attempts(self) -> int:
        """Tries in all, the first included: ``retries + 1``."""
        return self.retries + 1

    def delay(self, attempt: int, retry_after: str | None = None) -> float:
        """Seconds to wait after the failed ``attempt`` (0-based); see :meth:`wait`."""
        wait = self.backoff_s * float(2**attempt)
        if retry_after is not None:
            with contextlib.suppress(ValueError):  # an HTTP date: keep the backoff
                wait = max(float(retry_after), 0.0)
        return min(wait, self.max_backoff_s)


class RetryableStatusError(Exception):
    """Raised inside an attempt to ask :func:`with_retries` for another one."""

    def __init__(self, response: httpx.Response) -> None:
        super().__init__(f"HTTP {response.status_code}")
        self.response = response
        self.retry_after: str | None = response.headers.get("retry-after")


async def with_retries[T](
    policy: CommonRetryPolicy | None, attempt: Callable[[bool], Awaitable[T]]
) -> T:
    """Run ``attempt(final)`` until it returns, at most ``policy.retries + 1`` times.

    ``final`` is true on the last attempt: the attempt then handles every
    status itself. Before that, it raises :class:`RetryableStatusError` for a
    status the policy retries (see :func:`retryable`).
    """
    if policy is None:
        return await attempt(True)
    for n in range(policy.retries):
        try:
            return await attempt(False)
        except RetryableStatusError as busy:
            await _sleep(policy.wait(n, busy.response))
        except httpx.TransportError:
            if not getattr(policy, "transport_errors", True):
                raise
            await _sleep(policy.wait(n))
    return await attempt(True)


def retryable(policy: CommonRetryPolicy | None, response: httpx.Response, final: bool) -> bool:
    """Whether this response should be tried again."""
    return policy is not None and not final and policy.should_retry(response)


__all__ = ["RetryPolicy", "RetryableStatusError", "retryable", "with_retries"]
