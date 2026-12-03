"""Async fetches over :mod:`firms_client.sources` and :mod:`firms_client.hotspots`.

They take your ``httpx.AsyncClient``: timeouts, retries and pooling stay
yours, and transport errors propagate.

Yearly archives are downloaded once into a data directory and read from
there afterwards: they are static, and a national VIIRS year is a few MB.
Downloads are streamed to a ``.part`` file and renamed when complete, so a
file that exists is whole. The area API is near-real-time and never cached.

Every fetch takes an optional :class:`~firms_client.retry.RetryPolicy`;
without one, a request is made once.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from firms_client.errors import FirmsError
from firms_client.hotspots import Hotspot, is_hotspot_csv, parse_csv
from firms_client.retry import RetryableStatusError, RetryPolicy, retryable, with_retries
from firms_client.sources import (
    ArchiveProduct,
    BBox,
    archive_filename,
    archive_url,
    area_url,
    area_windows,
)

if TYPE_CHECKING:
    import httpx

#: The data root the agent-engineering-studio libraries share; this one uses
#: ``$DATA_ROOT/firms-client``.
ENV_DATA_ROOT = "DATA_ROOT"
#: An override of the data directory for this library alone, kept for compatibility.
ENV_DATA_DIR = "FIRMS_DATA_DIR"
#: The folder of ``DATA_ROOT`` this library owns.
DATA_ROOT_FOLDER = "firms-client"
#: The environment variable the MAP_KEY is read from (:func:`map_key_from_env`).
ENV_MAP_KEY = "FIRMS_MAP_KEY"

_CHUNK = 1 << 16


def default_directory() -> Path:
    """The data directory: every download goes there, and is read from there.

    In order (an explicit ``directory=`` argument always wins over all of
    them), each read from the environment, else from the ``.env`` file of
    the current directory:

    * ``FIRMS_DATA_DIR``: this library's own directory (kept for
      compatibility);
    * ``DATA_ROOT``: the data root shared by the agent-engineering-studio
      libraries; this one uses ``$DATA_ROOT/firms-client``;
    * else ``firms-client`` in the user cache (``$XDG_CACHE_HOME``, or
      ``~/.cache``).

    Archives, the static mask, WorldCover and ``sync.json`` all live in it.
    """
    configured = _setting(ENV_DATA_DIR)
    if configured:
        return Path(configured).expanduser()
    root = _setting(ENV_DATA_ROOT)
    if root:
        return Path(root).expanduser() / DATA_ROOT_FOLDER
    cache = os.environ.get("XDG_CACHE_HOME", "").strip() or "~/.cache"
    return Path(cache).expanduser() / DATA_ROOT_FOLDER


def _setting(name: str) -> str | None:
    return os.environ.get(name, "").strip() or env_file_value(name)


def map_key_from_env() -> str | None:
    """``FIRMS_MAP_KEY`` from the environment, else from the current directory's ``.env``."""
    return _setting(ENV_MAP_KEY)


def env_file_value(name: str, path: Path | None = None) -> str | None:
    """The value of ``name`` in a ``.env`` file (default: the current directory's).

    Plain ``NAME=value`` lines; ``export``, quotes and ``#`` comments are
    understood. The environment is not changed.
    """
    path = path or Path.cwd() / ".env"
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip().removeprefix("export ").strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip() != name:
            continue
        value = value.strip()
        if value[:1] in "\"'" and value[:1] == value[-1:] and len(value) > 1:
            return value[1:-1]
        return value.split(" #", 1)[0].strip() or None
    return None


async def download_archive(
    client: httpx.AsyncClient,
    product: ArchiveProduct,
    year: int,
    country: str,
    directory: Path | None = None,
    *,
    retry: RetryPolicy | None = None,
) -> Path | None:
    """The yearly CSV in ``directory``, downloaded if missing; ``None`` when not published.

    ``directory`` defaults to :func:`default_directory`. A file already there
    is returned without asking FIRMS; delete it to download it again. A year
    not published is not remembered, since it may be published later.
    """
    directory = directory or default_directory()
    path = directory / archive_filename(product, year, country)
    if path.exists():
        return path
    partial = path.with_name(f"{path.name}.part")
    url = archive_url(product, year, country)

    async def attempt(final: bool) -> bool:
        async with client.stream("GET", url) as response:
            if response.status_code == 404:
                return False
            if retryable(retry, response, final):
                raise RetryableStatusError(response)
            response.raise_for_status()
            directory.mkdir(parents=True, exist_ok=True)
            with partial.open("wb") as out:
                async for chunk in response.aiter_bytes(_CHUNK):
                    out.write(chunk)
        return True

    try:
        if not await with_retries(retry, attempt):
            return None
        with partial.open(encoding="utf-8", errors="replace") as part:
            head = part.read(400)
        if not is_hotspot_csv(head):
            raise FirmsError(f"FIRMS archive did not return a CSV: {head[:200]!r}")
        partial.rename(path)
    finally:
        partial.unlink(missing_ok=True)
    return path


async def fetch_archive_csv(
    client: httpx.AsyncClient,
    product: ArchiveProduct,
    year: int,
    country: str,
    directory: Path | None = None,
    *,
    retry: RetryPolicy | None = None,
) -> str | None:
    """The raw yearly CSV, via :func:`download_archive`; ``None`` when not published."""
    path = await download_archive(client, product, year, country, directory, retry=retry)
    return path.read_text(encoding="utf-8") if path is not None else None


async def fetch_archive(
    client: httpx.AsyncClient,
    product: ArchiveProduct,
    year: int,
    country: str,
    directory: Path | None = None,
    *,
    retry: RetryPolicy | None = None,
) -> list[Hotspot] | None:
    """One year of a country's archive, parsed; ``None`` when not published."""
    text = await fetch_archive_csv(client, product, year, country, directory, retry=retry)
    return parse_csv(text) if text is not None else None


def area_error(status_code: int, text: str) -> str | None:
    """Why an answer of the area API is not data, or ``None`` when it is.

    For an application that makes the request itself. A hotspot CSV with
    HTTP 200 is data, and so is an empty body: no detection in the box. A
    bad key or source is HTTP 400 with plain text, and an error page may
    come with HTTP 200: both give the message :func:`fetch_area` raises.
    """
    if status_code == 200 and (is_hotspot_csv(text) or not text.strip()):
        return None
    return f"FIRMS area API (HTTP {status_code}): {text[:200].strip()}"


async def fetch_area(
    client: httpx.AsyncClient,
    map_key: str,
    source: str,
    bbox: BBox,
    *,
    days: int = 1,
    on_date: date | None = None,
    retry: RetryPolicy | None = None,
) -> list[Hotspot]:
    """Detections of ``source`` over ``bbox``. A bad key or source raises :class:`FirmsError`.

    Without ``on_date``, the last ``days`` days up to today; with it, the
    ``days`` days starting on ``on_date`` (1 to 5).
    """
    url = area_url(map_key, source, bbox, days=days, on_date=on_date)

    async def attempt(final: bool) -> httpx.Response:
        response = await client.get(url)
        if retryable(retry, response, final):
            raise RetryableStatusError(response)
        return response

    response = await with_retries(retry, attempt)
    error = area_error(response.status_code, response.text)
    if error is not None:
        raise FirmsError(error)
    return parse_csv(response.text)


async def fetch_area_range(
    client: httpx.AsyncClient,
    map_key: str,
    source: str,
    bbox: BBox,
    start: date,
    end: date,
    *,
    retry: RetryPolicy | None = None,
) -> list[Hotspot]:
    """Detections from ``start`` to ``end`` (both included), in 5-day requests.

    The windows are fetched one after the other, to stay gentle with the
    MAP_KEY's transaction limit (two transactions per day of the range, of
    5,000 per 10 minutes); pass a ``retry`` policy for long ranges.
    Use an ``*_SP`` source for anything older than a few months.
    """
    out: list[Hotspot] = []
    for on_date, days in area_windows(start, end):
        out += await fetch_area(
            client, map_key, source, bbox, days=days, on_date=on_date, retry=retry
        )
    return out
