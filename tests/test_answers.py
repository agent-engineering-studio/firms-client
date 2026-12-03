from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from collections.abc import Callable, Coroutine, Iterator
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from limen_common import BBox

from firms_client import ENV_DATA_DIR, ENV_MAP_KEY, FirmsError
from firms_client import answers as m
from firms_client import retry as retry_module

FIXTURES = Path(__file__).parent / "fixtures"
VIIRS = (FIXTURES / "viirs-snpp_2025_Italy_sample.csv").read_bytes()
MODIS = (FIXTURES / "modis_2025_Italy_sample.csv").read_bytes()
NORTH = [6.0, 44.0, 14.0, 47.6]
CALLS: list[str] = []


def handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    CALLS.append(url)
    if "/country/viirs-snpp/" in url and url.endswith(("_2024_Italy.csv", "_2025_Italy.csv")):
        return httpx.Response(200, content=VIIRS)
    if url.endswith("modis_2025_Italy.csv"):
        return httpx.Response(200, content=MODIS)
    if "/country/" in url:
        return httpx.Response(404, json={"error": "not found"})
    return httpx.Response(200, content=VIIRS)


TRANSPORT = httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    async def sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(retry_module, "_sleep", sleep)
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    monkeypatch.delenv(ENV_MAP_KEY, raising=False)
    monkeypatch.delenv(m.ENV_EXPORT_DIR, raising=False)
    CALLS.clear()
    return tmp_path


def run[T](body: Callable[[httpx.AsyncClient], Coroutine[Any, Any, T]]) -> T:
    async def main() -> T:
        async with httpx.AsyncClient(transport=TRANSPORT) as client:
            return await body(client)

    return asyncio.run(main())


def test_the_core_imports_no_heavy_dependency() -> None:
    code = (
        "import sys, firms_client; "
        "heavy = ('mcp', 'anthropic', 'rasterio', 'numpy'); "
        "sys.exit(any(m in sys.modules for m in heavy))"
    )
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def test_fire_history_counts_years_and_reports_gaps() -> None:
    h = run(lambda c: m.fire_history(c, "Italy", first_year=2023, last_year=2025))
    assert list(h["years"]) == ["2024", "2025"]
    assert h["not_published"] == [2023]
    assert h["years"]["2025"]["detections"] == 24
    assert sum(h["years"]["2025"]["by_type"].values()) == 24
    assert h["most_fires"][0] in {"2024", "2025"} and h["attribution"]
    north = run(lambda c: m.fire_history(c, "Italy", first_year=2025, last_year=2025, bbox=NORTH))
    assert north["years"]["2025"]["detections"] < 24
    assert north["query"]["bbox"] == tuple(NORTH)


def test_fire_history_defaults_to_the_whole_product_up_to_last_year() -> None:
    today = date(2026, 12, 3)
    h = run(lambda c: m.fire_history(c, "Italy", product="modis", first_year=1990, today=today))
    assert int(min(h["not_published"])) == 2000
    assert int(max(h["not_published"])) == 2024 and "2025" in h["years"]
    with pytest.raises(ValueError, match="does not read the clock"):
        run(lambda c: m.fire_history(c, "Italy"))


def test_archive_digest_is_small_and_queried() -> None:
    d = run(lambda c: m.archive_digest(c, "Italy", 2025, top_events=2))
    assert d["query"] == {"country": "Italy", "year": 2025, "product": "viirs-snpp", "bbox": None}
    assert d["detections"] == 24 and len(d["events"]["largest"]) <= 2
    assert len(json.dumps(d)) < 4000
    modis = run(lambda c: m.archive_digest(c, "Italy", 2025, product="modis"))
    assert modis["events"]["radius_m"] == 2000.0
    with pytest.raises(FirmsError, match="English name"):
        run(lambda c: m.archive_digest(c, "Atlantis", 2025))


def test_bbox_validation() -> None:
    for bad in ([1, 2, 3], [10, 40, 9, 41], [0, 50, 10, 40], [-200, 0, 0, 10]):
        with pytest.raises(ValueError, match="west"):
            run(lambda c, box=bad: m.archive_digest(c, "Italy", 2025, bbox=box))  # type: ignore[misc]
    with pytest.raises(ValueError, match="required"):
        run(lambda c: m.area_digest(c, None, map_key="KEY"))  # type: ignore[arg-type]


def test_area_digest_last_days_and_range() -> None:
    d = run(lambda c: m.area_digest(c, NORTH, map_key="KEY", days=2))
    assert d["query"]["last_days"] == 2 and CALLS[-1].endswith("/2")
    r = run(
        lambda c: m.area_digest(
            c, NORTH, map_key="KEY", source="MODIS_SP", start=date(2025, 7, 1), end=date(2025, 7, 7)
        )
    )
    assert r["query"]["start"] == "2025-07-01" and r["events"]["radius_m"] == 2000.0
    assert r["detections"] == 48
    with pytest.raises(ValueError, match="together"):
        run(lambda c: m.area_digest(c, NORTH, map_key="KEY", start=date(2025, 7, 1)))


def test_export_writes_only_inside_the_export_directory(isolated: Path) -> None:
    out = run(lambda c: m.export_geojson(c, "Italy", 2025, "italy-2025.geojson"))
    path = Path(out["path"])
    assert path == isolated / "exports" / "italy-2025.geojson"
    features = json.loads(path.read_text())["features"]
    assert len(features) == out["features"] and {
        f["properties"]["detection_type"] for f in features
    } == {0}
    everything = run(
        lambda c: m.export_geojson(
            c, "Italy", 2025, "all.geojson", fires_only=False, directory=isolated
        )
    )
    assert everything["features"] == 24
    for bad in ("../x.geojson", "/etc/x.geojson", "x.json", ".hidden.geojson", "a/b.geojson"):
        with pytest.raises(ValueError, match="plain name"):
            run(lambda c, name=bad: m.export_geojson(c, "Italy", 2025, name))  # type: ignore[misc]
    with pytest.raises(FirmsError):
        run(lambda c: m.export_geojson(c, "Italy", 2011, "x.geojson"))


def test_export_directory(monkeypatch: pytest.MonkeyPatch, isolated: Path) -> None:
    assert m.export_directory() == isolated / "exports"
    monkeypatch.setenv(m.ENV_EXPORT_DIR, "/srv/exports")
    assert m.export_directory() == Path("/srv/exports")


NRT = "\n".join(line.rsplit(",", 1)[0] for line in VIIRS.decode().splitlines()) + "\n"


def nrt_handler(request: httpx.Request) -> httpx.Response:
    if "/api/area/" in str(request.url):
        return httpx.Response(200, text=NRT)
    return handler(request)


def test_area_digest_with_a_static_mask() -> None:
    async def go(**kwargs: Any) -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(nrt_handler)) as client:
            return await m.area_digest(client, NORTH, map_key="KEY", **kwargs)

    plain = asyncio.run(go())
    assert plain["by_type"]["unknown"] == 24 and "static_mask" not in plain
    assert any("have no type" in c for c in plain["caveats"])
    with pytest.raises(ValueError, match="fetch_static_mask needs last_year or today"):
        asyncio.run(go(mask_country="Italy"))
    masked = asyncio.run(go(mask_country="Italy", today=date(2026, 12, 3)))
    assert masked["query"]["mask_country"] == "Italy"
    assert masked["static_mask"]["years"] == [2024, 2025]
    relabelled = sum(masked["static_mask"]["relabelled"].values())
    assert relabelled > 0 and masked["by_type"]["unknown"] == 24 - relabelled
    assert masked["fires"] < plain["fires"]
    assert not any("have no type" in c for c in masked["caveats"])
    assert any("static-source mask" in c for c in masked["caveats"])


def test_season_digest() -> None:
    today = date(2026, 12, 3)
    d = run(lambda c: m.season_digest(c, "Italy", 2025, first_year=2023, bbox=NORTH, today=today))
    assert d["of"] == 2 and d["query"]["bbox"] == tuple(NORTH) and d["attribution"]
    assert "description" in d and "not burnt area" in d["measure"]
    month = run(lambda c: m.season_digest(c, "Italy", 2025, month=1, today=today))
    assert month["year"] == 2025 and month["query"]["month"] == 1
    with pytest.raises(ValueError, match="month"):
        run(lambda c: m.season_digest(c, "Italy", 2025, month=13, today=today))
    with pytest.raises(ValueError, match="season_anomaly needs last_year or today"):
        run(lambda c: m.season_digest(c, "Italy", 2025))


class _Land:
    def shares(self, latitude: float, longitude: float, radius_m: float) -> dict[int, float]:
        return {10: 1.0}

    def __enter__(self) -> _Land:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


@pytest.fixture
def land(monkeypatch: pytest.MonkeyPatch) -> None:
    import contextlib

    @contextlib.contextmanager
    def fake(enabled: bool) -> Iterator[_Land | None]:
        yield _Land() if enabled else None

    monkeypatch.setattr(m, "_land", fake)


ITALY = [6.0, 36.0, 19.0, 47.6]


def test_fires_in_area_answers_as_facts(land: None) -> None:
    found = run(lambda c: m.fires_in_area(c, "Italy", 2025, ITALY, land_cover=True))
    assert found["measured"] is True and found["detections"] == 24
    assert found["window"] == {"start": "2025-01-01", "end": "2025-12-31"}
    assert found["sources"][0].endswith("viirs-snpp_2025_Italy.csv")
    assert found["largest_events"][0]["land"]["kind"] == "wildfire"


def test_fires_in_area_without_an_archive_is_not_measured() -> None:
    found = run(lambda c: m.fires_in_area(c, "Italy", 2019, ITALY))
    assert found["measured"] is False and found["fires"] is None
    assert "English name" in found["not_measured_because"]
    with pytest.raises(ValueError, match="inside 2019"):
        run(lambda c: m.fires_in_area(c, "Italy", 2019, ITALY, start=date(2018, 1, 1)))


def test_event_facts_for_the_largest_event(land: None) -> None:
    places = [{"name": "Bienno", "latitude": 45.93, "longitude": 10.29, "kind": "comune"}]
    found = run(lambda c: m.event_facts(c, "Italy", 2025, ITALY, places=places))
    assert found["answer"] == "event" and found["land_cover"]["kind"] == "wildfire"
    assert found["nearest_places"][0]["name"] == "Bienno"
    with pytest.raises(FirmsError, match="presence-only"):
        run(lambda c: m.event_facts(c, "Italy", 2025, [12.0, 42.0, 12.1, 42.1]))


def test_trust_at_and_land_cover_needs_its_extra(
    land: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    found = run(lambda c: m.trust_at(c, 45.97, 10.28))
    assert found["measured"] is True and found["reliability"]["score"] == 1.0
    bare = run(lambda c: m.trust_at(c, 45.97, 10.28, land_cover=False))
    assert bare["measured"] is False


def test_the_land_helper_explains_the_missing_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    with pytest.raises(FirmsError, match="landcover extra"), m._land(True):
        pass
    with m._land(False) as nothing:
        assert nothing is None


def test_area_digest_with_land_cover(land: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_MAP_KEY, "KEY")
    digest = run(lambda c: m.area_digest(c, NORTH, map_key="KEY", land_cover=True))
    assert all("land" in e for e in digest["events"]["largest"])


def test_the_answer_rules_name_the_functions() -> None:
    import firms_client

    rules = firms_client.ANSWER_RULES
    assert "presence-only" in rules and "near-real-time rows have no" in rules
    assert "NASA" in rules and "{" not in rules
    for name in ("area_digest", "detection_odds", "check_answer", "trust_at", "fires_in_area"):
        assert name in rules and callable(getattr(firms_client, name))


def test_area_digest_reads_the_key_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(FirmsError, match="MAP_KEY"):
        run(lambda c: m.area_digest(c, NORTH))
    monkeypatch.setenv(ENV_MAP_KEY, "KEY")
    assert m.require_map_key() == "KEY"
    assert run(lambda c: m.area_digest(c, NORTH))["detections"] == 24


def test_failure_message_is_for_anticipated_errors_only() -> None:
    assert m.failure_message(FirmsError("no archive")) == "no archive"
    assert m.failure_message(ValueError("bbox is [west, south, east, north]")) is not None
    assert m.failure_message(KeyError("bug")) is None
    with pytest.raises(FirmsError) as caught:
        run(lambda c: m.archive_digest(c, "Atlantis", 2025))
    assert "English name" in (m.failure_message(caught.value) or "")


def test_answer_client_and_parse_bbox() -> None:
    async def go() -> dict[str, Any]:
        async with m.answer_client(TRANSPORT) as client:
            assert client.timeout.read == 120
            return await m.fire_history(client, "Italy", first_year=2025, last_year=2025)

    assert asyncio.run(go())["years"]["2025"]["detections"] == 24
    assert m.parse_bbox(None) is None
    assert m.parse_bbox([6, 44, 14, 47.6]) == (6.0, 44.0, 14.0, 47.6)
    box = m.parse_bbox([6, 44, 14, 47.6])
    assert isinstance(box, BBox) and box.west == 6.0 and box.north == 47.6


def test_detection_odds_and_check_answer() -> None:
    odds = m.detection_odds(542)
    assert odds["size_class"]["from_ha"] == 300.0
    checked = m.check_answer(f"FIRMS saw {odds['seen']} of {odds['perimeters'] + 1}.", odds)
    assert checked["faithful"] is False and checked["not_in_facts"] == [str(odds["perimeters"] + 1)]
    assert m.check_answer(f"FIRMS saw {odds['seen']}.", odds)["faithful"] is True


def test_trust_at_checks_the_coordinates() -> None:
    with pytest.raises(ValueError, match="latitude"):
        run(lambda c: m.trust_at(c, 95, 10))


def test_the_facts_need_a_box_and_a_published_year() -> None:
    with pytest.raises(ValueError, match="required"):
        run(lambda c: m.fires_in_area(c, "Italy", 2025, None))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="required"):
        run(lambda c: m.event_facts(c, "Italy", 2025, None))  # type: ignore[arg-type]
    with pytest.raises(FirmsError, match="English name"):
        run(lambda c: m.event_facts(c, "Italy", 2019, ITALY, land_cover=False))


def test_trust_at_with_a_static_mask() -> None:
    found = run(
        lambda c: m.trust_at(
            c, 45.97, 10.28, mask_country="Italy", land_cover=False, today=date(2026, 12, 3)
        )
    )
    assert found["measured"] is True


def test_the_land_helper_opens_the_synced_worldcover(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("rasterio")
    from firms_client import landcover

    monkeypatch.setattr(landcover.WorldCover, "synced", classmethod(lambda cls: _Land()))
    with m._land(True) as land:
        assert isinstance(land, _Land)
