"""The MAP_KEY never leaves in an exception, a log line or a CLI message."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import traceback
from collections.abc import Callable, Coroutine
from typing import Any

import httpx
import pytest

from firms_client import FirmsError, data_availability, fetch_area, map_key_status, redact
from firms_client import redaction as redact_module
from firms_client.cli import main
from firms_client.client import ENV_MAP_KEY
from firms_client.redaction import MASK, RedactingFilter, install, redacting, scrub

KEY = "0123456789abcdef0123456789abcdef"
BBOX = (6.0, 36.0, 19.0, 47.6)


@pytest.fixture(autouse=True)
def forget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redact_module, "_SENT", set())


def run[T](
    handler: Callable[[httpx.Request], httpx.Response],
    body: Callable[[httpx.AsyncClient], Coroutine[Any, Any, T]],
) -> T:
    async def main() -> T:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await body(client)

    return asyncio.run(main())


def refused(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"cannot reach {request.url}", request=request)


def every_text(error: BaseException) -> str:
    """All an exception can show: message, repr, traceback, request URLs, chain."""
    parts = ["".join(traceback.format_exception(error))]
    current: BaseException | None = error
    while current is not None:
        parts += [str(current), repr(current)]
        if isinstance(current, httpx.HTTPError):
            with contextlib.suppress(RuntimeError):  # an error without its request
                parts += [str(current.request.url), repr(current.request)]
        if isinstance(current, httpx.HTTPStatusError):
            parts.append(str(current.response.request.url))
        current = current.__cause__ or current.__context__
    return "\n".join(parts)


def test_redact_takes_the_key_out_of_firms_urls_and_named_keys() -> None:
    url = f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{KEY}/VIIRS_SNPP_NRT/6,36,19,47.6/1"
    assert redact(url) == (
        f"https://firms.modaps.eosdis.nasa.gov/api/area/csv/{MASK}/VIIRS_SNPP_NRT/6,36,19,47.6/1"
    )
    assert KEY not in redact(f"/api/data_availability/csv/{KEY}/ALL")
    assert redact(f"mapkey_status/?MAP_KEY={KEY}&x=1") == f"mapkey_status/?MAP_KEY={MASK}&x=1"
    assert (
        redact(f"a proxy at https://proxy/{KEY}/MODIS_NRT", KEY)
        == f"a proxy at https://proxy/{MASK}/MODIS_NRT"
    )
    assert redact("Invalid MAP_KEY.", "KEY") == "Invalid MAP_KEY."  # a short word is no key


@pytest.mark.parametrize(
    ("handler", "error"),
    [
        (refused, httpx.ConnectError),
        (lambda r: httpx.Response(400, text="Invalid MAP_KEY."), FirmsError),
        (lambda r: httpx.Response(200, text=f"<html>echo {r.url}</html>"), FirmsError),
    ],
)
def test_a_failing_area_request_never_shows_the_key(
    handler: Callable[[httpx.Request], httpx.Response],
    error: type[Exception],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="httpx")
    with pytest.raises(error) as raised:
        run(handler, lambda c: fetch_area(c, KEY, "VIIRS_SNPP_NRT", BBOX))
    assert KEY not in every_text(raised.value)
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "HTTP Request: GET" in logged or handler is refused  # httpx did log the URL
    assert KEY not in caplog.text and KEY not in logged


def test_a_proxy_url_loses_the_key_too(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="httpx")

    async def body(client: httpx.AsyncClient) -> None:
        await fetch_area(client, KEY, "VIIRS_SNPP_NRT", BBOX)  # remembered once sent
        await client.get(f"https://proxy.example/firms/{KEY}/MODIS_NRT/1")

    run(lambda r: httpx.Response(200, text=""), body)
    assert caplog.records and KEY not in caplog.text


def test_service_errors_never_show_the_key(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="httpx")
    for handler in (refused, lambda r: httpx.Response(500, text="busy")):
        with pytest.raises(httpx.HTTPError) as raised:
            run(handler, lambda c: map_key_status(c, KEY))
        assert KEY not in every_text(raised.value)
        with pytest.raises(httpx.HTTPError) as raised:
            run(handler, lambda c: data_availability(c, KEY))
        assert KEY not in every_text(raised.value)
    with pytest.raises(FirmsError) as found:
        run(lambda r: httpx.Response(400, text=f"bad key {KEY}"), lambda c: map_key_status(c, KEY))
    assert KEY not in str(found.value)
    assert KEY not in caplog.text


def test_the_cli_never_prints_the_key(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(ENV_MAP_KEY, KEY)
    transport = httpx.MockTransport(lambda r: httpx.Response(503, text=f"down: {r.url}"))
    assert main(["area", "--bbox", "6,36,19,47.6"], transport=transport) == 1
    err = capsys.readouterr().err
    assert "HTTP 503" in err and KEY not in err


def test_scrub_and_the_filter() -> None:
    request = httpx.Request("GET", f"https://x/api/area/csv/{KEY}/S/1,2,3,4/1")
    inner = httpx.ReadTimeout(f"slow {request.url}", request=request)
    try:
        try:
            raise inner
        except httpx.ReadTimeout as exc:
            raise RuntimeError(f"wrapped {KEY}") from exc
    except RuntimeError as outer:
        scrub(outer, KEY)
        assert KEY not in every_text(outer)
    assert KEY not in str(httpx.TimeoutException("no request").args)  # nothing to scrub
    scrub(httpx.TimeoutException(f"no request {KEY}"), KEY)

    with pytest.raises(ValueError, match=r"\*\*\*"), redacting(KEY):
        raise ValueError(f"key {KEY}")

    record = logging.LogRecord("x", logging.INFO, __file__, 1, "GET %s", (request.url,), None)
    assert RedactingFilter().filter(record) and KEY not in record.getMessage()
    broken = logging.LogRecord("x", logging.INFO, __file__, 1, "%d", ("nan",), None)
    assert RedactingFilter().filter(broken)
    plain = logging.LogRecord("x", logging.INFO, __file__, 1, "nothing %s", ("here",), None)
    assert RedactingFilter().filter(plain) and plain.args == ("here",)

    install("httpx")  # once only
    filters = logging.getLogger("httpx").filters
    assert sum(isinstance(f, RedactingFilter) for f in filters) == 1
