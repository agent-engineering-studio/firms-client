"""The MAP_KEY out of every message: URLs, ``httpx`` errors and log lines.

The area API carries the MAP_KEY in the URL path
(``…/api/area/csv/{MAP_KEY}/…``), ``data_availability`` too, and the key
status in the query (``?MAP_KEY=…``). A URL ends up in an
``httpx.HTTPStatusError`` message, in the ``request`` of any ``httpx`` error,
and in the INFO line ``httpx`` logs for every request. This module takes it
out of all three:

* :func:`redact` replaces the key in a text: the keys you name, the keys this
  library has sent (kept in memory, for the log lines; from
  :data:`MIN_KEY_LENGTH` characters up), and whatever sits where FIRMS URLs
  put a key;
* :func:`scrub` rewrites an exception, and the ones it was raised from, in
  place: its message and its request's URL;
* :class:`RedactingFilter` does it to log records. It is installed on the
  ``httpx`` logger when this module is imported (``import firms_client``
  does), so its request lines never show a key; add it to your own handlers
  for anything else that logs URLs.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Final

import httpx

#: What a key is replaced with.
MASK: Final = "***"

#: Where a FIRMS URL carries a key: the path after ``area/csv/`` and
#: ``data_availability/csv/``, and the ``MAP_KEY`` query parameter.
_PLACES: Final = (
    re.compile(r"(/area/csv/)[^/\s'\"?#]+"),
    re.compile(r"(/data_availability/csv/)[^/\s'\"?#]+"),
    re.compile(r"(MAP_KEY=)[^&\s'\"#]+", re.IGNORECASE),
)

#: The shortest text taken for a key: a MAP_KEY is 32 characters, and a
#: shorter word (``KEY`` in a test) would be cut out of every message.
MIN_KEY_LENGTH: Final = 8

#: The keys this library has sent, so that a log line through a proxy (whose
#: URL has another shape) still loses them. Memory only, never written.
_SENT: set[str] = set()


def remember(key: str) -> str:
    """Note ``key`` as one to redact from now on, and return it."""
    if len(key) >= MIN_KEY_LENGTH:
        _SENT.add(key)
    return key


def redact(text: str, *keys: str | None) -> str:
    """``text`` with every MAP_KEY replaced by :data:`MASK`; see the module."""
    for key in sorted(
        {k for k in (*keys, *_SENT) if k and len(k) >= MIN_KEY_LENGTH}, key=len, reverse=True
    ):
        text = text.replace(key, MASK)
    for place in _PLACES:
        text = place.sub(rf"\g<1>{MASK}", text)
    return text


def redact_url(url: str | httpx.URL, *keys: str | None) -> str:
    """A URL as text, without its MAP_KEY."""
    return redact(str(url), *keys)


def scrub(error: BaseException, *keys: str | None) -> BaseException:
    """``error`` without the MAP_KEY, changed in place, and returned.

    Its arguments (the message ``str(error)`` shows), the URL of its
    ``httpx`` request and the same for every exception it was raised from or
    during (``__cause__``, ``__context__``).
    """
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        current.args = tuple(redact(a, *keys) if isinstance(a, str) else a for a in current.args)
        if isinstance(current, httpx.HTTPError):
            try:
                request = current.request
            except RuntimeError:  # an error raised without its request
                request = None
            if request is not None:
                request.url = httpx.URL(redact_url(request.url, *keys))
        current = current.__cause__ or current.__context__
    return error


@contextmanager
def redacting(*keys: str | None) -> Iterator[None]:
    """Any exception leaving the block goes through :func:`scrub` with ``keys`` first."""
    try:
        yield
    except Exception as error:
        scrub(error, *keys)
        raise


class RedactingFilter(logging.Filter):
    """A logging filter that takes the MAP_KEY out of every record it sees."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Rewrite the record's message without the key; never drop a record."""
        try:
            message = record.getMessage()
        except (TypeError, ValueError):  # a broken format: leave it to the handler
            return True
        clean = redact(message)
        if clean != message:
            record.msg, record.args = clean, ()
        return True


def install(logger: str = "httpx") -> None:
    """Add a :class:`RedactingFilter` to ``logger``, once."""
    target = logging.getLogger(logger)
    if not any(isinstance(f, RedactingFilter) for f in target.filters):
        target.addFilter(RedactingFilter())


install()

__all__ = [
    "MASK",
    "RedactingFilter",
    "install",
    "redact",
    "redact_url",
    "redacting",
    "remember",
    "scrub",
]
