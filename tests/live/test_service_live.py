"""The real service, weekly in CI (``.github/workflows/live.yml``): ``pytest -m live``.

Without ``FIRMS_MAP_KEY`` only the open parts run; with it, the key's status,
the data availability and the area API too: the date starts the window, the
``*_NRT`` rows have no ``type`` and the ``*_SP`` rows do, a 31-day range is 7
requests with no duplicate row, and the default source is up to date (first
checked by hand on 2026-12-03, issue #14). About 90 transactions of the
5,000 a key has every 10 minutes.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import date, timedelta
from typing import Any

import httpx
import pytest

from firms_client import (
    NRT_SOURCES,
    VIIRS_SNPP,
    archive_url,
    area_url,
    check_columns,
    data_availability,
    fetch_area,
    fetch_area_range,
    is_map_key,
    latest_archive,
    map_key_from_env,
    map_key_status,
    missing_days,
    parse_csv,
)

pytestmark = pytest.mark.live
KEY = map_key_from_env()
needs_key = pytest.mark.skipif(not KEY, reason="FIRMS_MAP_KEY is not set")
ITALY = (6.6, 36.6, 18.6, 47.1)
SICILY = (12.3, 36.6, 15.7, 38.4)
#: The default near-real-time source of the command line and ``area_digest``.
DEFAULT_SOURCE = "VIIRS_NOAA20_NRT"


def run(call: Any) -> Any:
    async def go() -> Any:
        async with httpx.AsyncClient(timeout=120) as client:
            return await call(client)

    return asyncio.run(go())


def test_last_year_is_archived_and_this_year_is_not() -> None:
    latest = run(lambda c: latest_archive(c, VIIRS_SNPP, "Italy", today=date.today()))
    assert latest == date.today().year - 1


def test_the_archive_columns_are_the_ones_read() -> None:
    async def header(client: httpx.AsyncClient) -> str:
        url = archive_url(VIIRS_SNPP, date.today().year - 1, "Italy")
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                return line
        return ""

    assert check_columns(run(header)) == {"missing": [], "unknown": []}


def test_the_missing_data_table_still_parses() -> None:
    found = run(missing_days)
    assert found.missing("VIIRS_SNPP", date(2022, 8, 1))


@needs_key
def test_the_key_and_the_availability() -> None:
    assert KEY is not None and is_map_key(KEY)
    status = run(lambda c: map_key_status(c, KEY))
    assert isinstance(status, dict) and status
    rows = run(lambda c: data_availability(c, KEY))
    assert rows and all(len(r) >= 3 for r in rows)


@needs_key
def test_one_day_of_the_area_api() -> None:
    assert KEY is not None
    rows = run(lambda c: fetch_area(c, KEY, DEFAULT_SOURCE, ITALY, days=1))
    assert isinstance(rows, list)


@needs_key
def test_the_default_source_is_up_to_date() -> None:
    assert KEY is not None
    rows = run(lambda c: data_availability(c, KEY, DEFAULT_SOURCE))
    assert date.fromisoformat(rows[0]["max_date"]) >= date.today() - timedelta(days=3)


@needs_key
def test_the_date_starts_the_window() -> None:
    assert KEY is not None
    day = date.today() - timedelta(days=10)
    rows = run(lambda c: fetch_area(c, KEY, DEFAULT_SOURCE, ITALY, days=2, on_date=day))
    assert rows, "no NOAA-20 detection over Italy in two days"
    assert {h.acq_date for h in rows} <= {day, day + timedelta(days=1)}


@needs_key
@pytest.mark.parametrize(
    ("source", "on_date", "has_type"),
    [(s, date.today() - timedelta(days=10), False) for s in NRT_SOURCES]
    + [(s, date(2025, 7, 20), True) for s in ("VIIRS_SNPP_SP", "MODIS_SP")],
)
def test_only_standard_processing_has_type(source: str, on_date: date, has_type: bool) -> None:
    assert KEY is not None

    async def get(client: httpx.AsyncClient) -> str:
        response = await client.get(area_url(KEY, source, ITALY, on_date=on_date))
        response.raise_for_status()
        return response.text

    text = run(get)
    assert ("type" in text.splitlines()[0].split(",")) is has_type
    types = {h.detection_type for h in parse_csv(text)}
    if has_type:
        assert types and None not in types
    else:
        assert types <= {None}


@needs_key
def test_a_month_is_seven_requests_with_no_duplicate() -> None:
    assert KEY is not None
    urls: list[str] = []

    async def count(request: httpx.Request) -> None:
        urls.append(str(request.url))

    async def go() -> Any:
        async with httpx.AsyncClient(timeout=120, event_hooks={"request": [count]}) as client:
            return await fetch_area_range(
                client, KEY, "VIIRS_SNPP_SP", SICILY, date(2025, 7, 1), date(2025, 7, 31)
            )

    rows = asyncio.run(go())
    assert len(urls) == 7
    seen = Counter((h.latitude, h.longitude, h.acq_date, h.acq_time) for h in rows)
    assert rows and max(seen.values()) == 1
    days = {h.acq_date for h in rows}
    assert min(days) == date(2025, 7, 1) and max(days) == date(2025, 7, 31)  # both edges
