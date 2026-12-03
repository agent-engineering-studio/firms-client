"""NASA FIRMS answers for assistants: small, JSON-ready digests and facts, never raw rows.

Every function here takes an :class:`httpx.AsyncClient` (:func:`answer_client`
makes one) and returns a plain dict, so whoever builds an assistant or a tool
server on this library turns each one into a tool with one call:

    async with answer_client() as client:
        await fire_history(client, "Italy", bbox=[12.4, 37.5, 15.7, 38.4])

An agent reads numbers computed here instead of counting tens of thousands
of detections itself; :data:`ANSWER_RULES` are the instructions to give the
model. The archive functions need no key; :func:`area_digest` reads the
MAP_KEY from ``FIRMS_MAP_KEY`` when none is passed (:func:`require_map_key`),
so the model never sees it. GeoJSON exports are written only inside
``FIRMS_EXPORT_DIR`` (default: ``exports`` in the data directory).

Bad arguments raise :class:`ValueError`, failures of FIRMS
:class:`~firms_client.FirmsError`, both with a message meant for the asker:
:func:`failure_message` gives it, and ``None`` for anything else (a bug).
The land cover (``land_cover=True``) needs the ``landcover`` extra.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from datetime import date
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

import httpx
from limen_common.http import RetryPolicy

from firms_client import facts
from firms_client.anomaly import season_anomaly
from firms_client.bulletin import Place
from firms_client.check import check_text
from firms_client.client import (
    ENV_MAP_KEY,
    default_directory,
    fetch_archive,
    fetch_area,
    fetch_area_range,
    map_key_from_env,
)
from firms_client.errors import FirmsError
from firms_client.events import cluster
from firms_client.export import to_geojson
from firms_client.hotspots import Hotspot, select, within
from firms_client.mask import fetch_static_mask
from firms_client.reliability import LATEST
from firms_client.sources import (
    ARCHIVE_PRODUCTS,
    BBox,
    archive_url,
    archive_years,
    resolve_last_year,
)
from firms_client.summary import ATTRIBUTION, TYPE_NAMES, summarize

if TYPE_CHECKING:
    from firms_client.landcover import LandCover

#: Where GeoJSON exports may be written (:func:`export_directory`).
ENV_EXPORT_DIR: Final = "FIRMS_EXPORT_DIR"

#: The archive products the functions take, by slug.
Product = Literal["viirs-snpp", "modis"]
#: The area API sources :func:`area_digest` takes.
Source = Literal[
    "VIIRS_SNPP_NRT",
    "VIIRS_NOAA20_NRT",
    "VIIRS_NOAA21_NRT",
    "MODIS_NRT",
    "VIIRS_SNPP_SP",
    "VIIRS_NOAA20_SP",
    "VIIRS_NOAA21_SP",
    "MODIS_SP",
]

#: The errors whose message is meant for the asker (:func:`failure_message`).
ANTICIPATED: Final[tuple[type[Exception], ...]] = (FirmsError, ValueError)

_PRODUCTS = {p.slug: p for p in ARCHIVE_PRODUCTS}
_RETRY = RetryPolicy()
_FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.geojson$")

ANSWER_RULES: Final = f"""\
NASA FIRMS active-fire detections, through firms-client {version("firms-client")}.

- Archives (no key): one country, one year. viirs-snpp from 2012, modis from
  2000, up to last year. Country is the English name as FIRMS writes it:
  Italy, Greece, United_States.
- Area API (MAP_KEY on the server): any bounding box [west, south, east, north].
  *_NRT sources: the last days, about 3 hours behind. *_SP sources: older
  periods, months behind but complete.
- A detection is a hot pixel, not a fire. "fires" counts what remains after
  dropping volcanoes, industry and offshore (FIRMS type 1-3) and
  low-confidence pixels; "events" groups neighbouring fires in space and time.
- High confidence does not mean fire: steelworks and gas flares are really
  hot. Only the FIRMS type says what burned, and near-real-time rows have no
  type, so industry shows up as fire there: pass mask_country to area_digest
  to drop it with a static-source mask learned from the archives.
- A lava flow outside the volcano mask is type 0 (vegetation) too.
- FIRMS is presence-only: no detection does not mean no fire. detection_odds
  says how often FIRMS saw a fire of a given size in Italy.
- fires_in_area, event_facts, trust_at and detection_odds answer as data:
  every number with its window, sources, licence and notes. "measured": false
  and null numbers mean nothing was read: say "not measured", never 0.
- What burnt is inferred from ESA WorldCover 2021 under the detections
  (land_cover): fields burn too, and the land says what burnt, not why.
- Quote numbers from these results only, and pass the text you wrote with the
  facts to check_answer before showing it: it lists the numbers the facts do
  not give. Pass on the notes.
- Anything published with these data must acknowledge NASA FIRMS:
  {ATTRIBUTION}
"""
"""The rules for whoever words answers from these functions.

Meant for whoever builds an assistant or a tool server on this module: give
it to the model as its instructions (a system prompt, the instructions of a
server). It says what the data means and what it does not: a detection is a
hot pixel, not a fire; near-real-time rows carry no type; no detection is not
no fire; not measured is not 0. The names it cites are the functions of
:mod:`firms_client.answers`, which a tool server exposes under the same names
(:func:`season_digest` as ``season_anomaly``).
"""


def answer_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    """The HTTP client the functions here are meant for: a 120 s timeout.

    The archives are tens of MB on a first call. ``transport`` is for tests.
    """
    return httpx.AsyncClient(timeout=120, transport=transport)


def failure_message(error: BaseException) -> str | None:
    """The message to show the asker for an :data:`ANTICIPATED` error, else ``None``.

    Bad arguments and failures of FIRMS say what went wrong and what to pass
    instead; any other exception is a bug and should surface as one.
    """
    return str(error) if isinstance(error, ANTICIPATED) else None


def require_map_key() -> str:
    """The MAP_KEY from ``FIRMS_MAP_KEY`` (or the ``.env``), or a :class:`FirmsError` saying how."""
    key = map_key_from_env()
    if not key:
        raise FirmsError(
            f"the area API needs a MAP_KEY: set {ENV_MAP_KEY} in the server's environment "
            "(free at https://firms.modaps.eosdis.nasa.gov/api/map_key/)"
        )
    return key


def parse_bbox(values: Sequence[float] | None) -> BBox | None:
    """``[west, south, east, north]`` in degrees as a :class:`limen_common.BBox`, or ``None``.

    Raises :class:`ValueError` unless there are four numbers, west < east and
    south < north, inside the globe.
    """
    if values is None:
        return None
    if len(values) != 4:
        raise ValueError("bbox is [west, south, east, north]")
    west, south, east, north = (float(v) for v in values)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("bbox must be [west, south, east, north] in degrees, west < east")
    return BBox(west, south, east, north)


def _type_counts(rows: Sequence[Hotspot]) -> dict[str, int]:
    counts = Counter(
        "unknown" if h.detection_type is None else TYPE_NAMES.get(h.detection_type, "unknown")
        for h in rows
    )
    return {name: counts.get(name, 0) for name in (*TYPE_NAMES.values(), "unknown")}


async def fire_history(
    client: httpx.AsyncClient,
    country: str,
    *,
    product: Product = "viirs-snpp",
    first_year: int | None = None,
    last_year: int | None = None,
    bbox: Sequence[float] | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Detections and vegetation fires per year for a country, from the open archives.

    ``country`` is the English name as FIRMS writes it (Italy, Greece,
    United_States); ``bbox`` ([west, south, east, north]) looks at one region
    of it. The first call for a country downloads its years; later calls read
    from disk. Years not published are listed in ``not_published``. The years
    run up to ``last_year``, else the year before ``today``: pass one of them
    (:class:`ValueError` without either; the library does not read the clock).
    """
    archive = _PRODUCTS[product]
    last = resolve_last_year(last_year, today, "fire_history")
    first = max(first_year if first_year is not None else archive.first_year, archive.first_year)
    area = parse_bbox(bbox)
    years: dict[str, Any] = {}
    missing = []
    for year in archive_years(archive, until=last):
        if year < first:
            continue
        rows = await fetch_archive(client, archive, year, country, retry=_RETRY)
        if rows is None:
            missing.append(year)
            continue
        rows = within(rows, area)
        years[str(year)] = {
            "detections": len(rows),
            "fires": len(select(rows)),
            "by_type": _type_counts(rows),
        }
    ranked = sorted(years, key=lambda y: years[y]["fires"], reverse=True)
    return {
        "query": {"country": country, "product": product, "bbox": area},
        "years": years,
        "most_fires": ranked[:3],
        "not_published": missing,
        "caveats": [
            "Counts are detections (hot pixels), not fires or burnt area.",
            "MODIS (1 km) and VIIRS (375 m) counts are not comparable with each other.",
            "FIRMS is presence-only: no detection does not mean no fire.",
        ],
        "attribution": ATTRIBUTION,
    }


async def archive_digest(
    client: httpx.AsyncClient,
    country: str,
    year: int,
    *,
    product: Product = "viirs-snpp",
    bbox: Sequence[float] | None = None,
    top_events: int = 10,
) -> dict[str, Any]:
    """One year of a country: counts by type and month, largest fire events, hottest cells.

    The :func:`~firms_client.summarize` digest, for "how was the 2025 fire
    season in Sicily?" (with Sicily's ``bbox``). Hot cells with a high
    ``not_vegetation_share`` are industry or volcanoes. A year not published
    raises :class:`~firms_client.FirmsError`.
    """
    area = parse_bbox(bbox)
    rows = await fetch_archive(client, _PRODUCTS[product], year, country, retry=_RETRY)
    if rows is None:
        raise FirmsError(_not_published(product, year, country))
    digest = summarize(within(rows, area), top_events=top_events, radius_m=_radius(product))
    return {"query": {"country": country, "year": year, "product": product, "bbox": area}, **digest}


async def area_digest(
    client: httpx.AsyncClient,
    bbox: Sequence[float],
    *,
    map_key: str | None = None,
    source: Source = "VIIRS_NOAA20_NRT",
    days: int = 1,
    start: date | None = None,
    end: date | None = None,
    top_events: int = 10,
    mask_country: str | None = None,
    land_cover: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    """The digest of the area API over ``bbox``: the last ``days``, or ``start`` to ``end``.

    ``map_key`` defaults to :func:`require_map_key` (``FIRMS_MAP_KEY``).
    With ``mask_country``, rows without ``type`` get it from that country's
    static-source mask (built from its archives on first use, then cached),
    so that industry and volcanoes drop out of the fires; the mask needs
    ``today`` (:func:`~firms_client.fetch_static_mask`). With
    ``land_cover``, each of the largest events gets what burnt under it
    (:func:`~firms_client.classify_burning`, the ``landcover`` extra).
    """
    area = parse_bbox(bbox)
    if area is None:
        raise ValueError("bbox is required")
    if (start is None) != (end is None):
        raise ValueError("start and end go together")
    key = map_key or require_map_key()
    window: dict[str, Any]
    if start is not None and end is not None:
        rows = await fetch_area_range(client, key, source, area, start, end, retry=_RETRY)
        window = {"start": start.isoformat(), "end": end.isoformat()}
    else:
        rows = await fetch_area(client, key, source, area, days=days, retry=_RETRY)
        window = {"last_days": days}
    mask_info: dict[str, Any] | None = None
    if mask_country is not None:
        mask = await fetch_static_mask(client, mask_country, retry=_RETRY, today=today)
        labelled = mask.label(rows)
        changed = Counter(
            TYPE_NAMES.get(after.detection_type, "unknown")
            for before, after in zip(rows, labelled, strict=True)
            if before.detection_type is None and after.detection_type is not None
        )
        rows = labelled
        years = mask.meta.get("years") or []
        mask_info = {
            "country": mask_country,
            "years": [min(years), max(years)] if years else None,
            "relabelled": dict(changed),
        }
    radius = _radius("modis" if source.startswith("MODIS") else "viirs-snpp")
    digest = summarize(rows, top_events=top_events, radius_m=radius)
    if land_cover:
        from firms_client.landcover import classify_burning_async

        events = cluster(select(rows), radius_m=radius)[:top_events]
        with _land(True) as land:
            assert land is not None
            for item, event in zip(digest["events"]["largest"], events, strict=True):
                item["land"] = (await classify_burning_async(event, land)).as_dict()
    query = {"source": source, "bbox": area, **window, "mask_country": mask_country}
    if mask_info is not None:
        digest["caveats"] = [c for c in digest["caveats"] if "have no type" not in c] + [
            f"A static-source mask learned from the {mask_country} archives labelled "
            f"{sum(mask_info['relabelled'].values())} detections as volcano, industry or "
            "offshore, and they were dropped from the fires. Detections that remain without "
            "type are presumed vegetation; a new industrial source would not be caught."
        ]
        return {"query": query, "static_mask": mask_info, **digest}
    return {"query": query, **digest}


async def season_digest(
    client: httpx.AsyncClient,
    country: str,
    year: int,
    *,
    month: int | None = None,
    product: Product = "viirs-snpp",
    bbox: Sequence[float] | None = None,
    first_year: int | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Was this year (or this month of it) unusual? :func:`~firms_client.season_anomaly`, as JSON.

    Fires against every other archive year, up to the year before ``today``
    (required: the library does not read the clock): rank, percentile, a
    robust z-score and a one-line description. A tool server names it
    ``season_anomaly``.
    """
    area = parse_bbox(bbox)
    found = await season_anomaly(
        client,
        country,
        year,
        month=month,
        bbox=area,
        product=_PRODUCTS[product],
        first_year=first_year,
        retry=_RETRY,
        today=today,
    )
    return {
        "query": {
            "country": country,
            "year": year,
            "month": month,
            "product": product,
            "bbox": area,
        },
        **found.as_dict(),
        "measure": "vegetation-fire detections kept by select(), not burnt area",
        "caveats": ["FIRMS is presence-only: no detection does not mean no fire."],
        "attribution": ATTRIBUTION,
    }


async def export_geojson(
    client: httpx.AsyncClient,
    country: str,
    year: int,
    filename: str,
    *,
    product: Product = "viirs-snpp",
    bbox: Sequence[float] | None = None,
    fires_only: bool = True,
    directory: Path | None = None,
) -> dict[str, Any]:
    """Save an archive year as a GeoJSON file to open in QGIS or a web map.

    ``filename`` is a plain name such as ``italy-2025.geojson``, never a path
    (:class:`ValueError` otherwise): the file is written in ``directory``,
    default :func:`export_directory`.
    """
    if not _FILENAME.match(filename):
        raise ValueError(
            "filename must be a plain name ending in .geojson, e.g. italy-2025.geojson"
        )
    rows = await fetch_archive(client, _PRODUCTS[product], year, country, retry=_RETRY)
    if rows is None:
        raise FirmsError(_not_published(product, year, country))
    rows = within(rows, parse_bbox(bbox))
    if fires_only:
        rows = select(rows)
    folder = directory or export_directory()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    path.write_text(json.dumps(to_geojson(rows)), encoding="utf-8")
    return {"path": str(path), "features": len(rows), "attribution": ATTRIBUTION}


@contextlib.contextmanager
def _land(enabled: bool) -> Iterator[LandCover | None]:
    """WorldCover from the data directory (``firms init``), else its public bucket."""
    if not enabled:
        yield None
        return
    import importlib.util

    if importlib.util.find_spec("rasterio") is None:
        raise FirmsError(
            "land cover needs the landcover extra: pip install 'firms-client[landcover]'"
        )
    from firms_client.landcover import WorldCover

    with WorldCover.synced() as land:
        yield land


def _window(year: int, start: date | None, end: date | None) -> tuple[date, date]:
    first, last = start or date(year, 1, 1), end or date(year, 12, 31)
    if first.year != year or last.year != year or first > last:
        raise ValueError(f"start and end must be inside {year}, start first")
    return first, last


async def fires_in_area(
    client: httpx.AsyncClient,
    country: str,
    year: int,
    bbox: Sequence[float],
    *,
    start: date | None = None,
    end: date | None = None,
    product: Product = "viirs-snpp",
    land_cover: bool = False,
    top_events: int = 3,
) -> dict[str, Any]:
    """Facts: the fires FIRMS saw in a box, ``start`` to ``end`` of one archive year (no key).

    :func:`firms_client.facts.area` on a country's archive: detections, fires,
    fire-days, events and the largest ones, with window, sources, licence and
    notes. ``land_cover``: what burnt under the largest events (ESA
    WorldCover). A year not published comes back with ``"measured": False``,
    null counts and ``not_measured_because``: not measured, never 0.
    """
    area = parse_bbox(bbox)
    if area is None:
        raise ValueError("bbox is required")
    first, last = _window(year, start, end)
    archive = _PRODUCTS[product]
    rows = await fetch_archive(client, archive, year, country, retry=_RETRY)
    with _land(land_cover and rows is not None) as land:
        found = facts.area(
            rows,
            area,
            start=first,
            end=last,
            product=product,
            sources=[archive_url(archive, year, country)],
            land=land,
            top_events=top_events,
            radius_m=_radius(product),
        )
    if rows is None:
        found["not_measured_because"] = _not_published(product, year, country)
    return found


async def event_facts(
    client: httpx.AsyncClient,
    country: str,
    year: int,
    bbox: Sequence[float],
    *,
    start: date | None = None,
    end: date | None = None,
    product: Product = "viirs-snpp",
    land_cover: bool = True,
    places: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """:func:`firms_client.facts.event` for the largest fire event in a box and window.

    When it burnt, how many detections, day and night, what land burnt, how
    far to trust it. ``places`` is your gazetteer, ``{"name", "latitude",
    "longitude", "kind"?}``: the facts name the nearest ones, so that a
    bulletin can say where. Write the bulletin from these facts only, then
    :func:`check_answer`. No fire in the box and window raises
    :class:`~firms_client.FirmsError`.
    """
    area = parse_bbox(bbox)
    if area is None:
        raise ValueError("bbox is required")
    first, last = _window(year, start, end)
    rows = await fetch_archive(client, _PRODUCTS[product], year, country, retry=_RETRY)
    if rows is None:
        raise FirmsError(_not_published(product, year, country))
    kept = [h for h in select(within(rows, area)) if first <= h.acq_date <= last]
    events = cluster(kept, radius_m=_radius(product))
    if not events:
        raise FirmsError(
            f"no vegetation fire in {list(area)} from {first} to {last}: FIRMS is "
            "presence-only, so this is not proof that nothing burnt"
        )
    gazetteer = [Place(**p) for p in places or ()]
    with _land(land_cover) as land:
        return facts.event(events[0], places=gazetteer, land=land, source=product)


async def trust_at(
    client: httpx.AsyncClient,
    latitude: float,
    longitude: float,
    *,
    mask_country: str | None = None,
    land_cover: bool = True,
    today: date | None = None,
) -> dict[str, Any]:
    """Facts: how far a detection at a place can be read as a vegetation fire, 0 to 1.

    :func:`firms_client.facts.place`. ``mask_country`` (e.g. Italy) checks the
    static-source mask (steelworks, flares, volcanoes; the first call downloads
    the archives, up to the year before ``today``, which it then needs);
    ``land_cover`` reads the land within 500 m. With neither,
    the place is not measured (score null).
    """
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("latitude is -90 to 90, longitude -180 to 180")
    mask = None
    if mask_country is not None:
        mask = await fetch_static_mask(client, mask_country, retry=_RETRY, today=today)
    with _land(land_cover) as land:
        return facts.place(latitude, longitude, mask=mask, land=land)


def check_answer(
    text: str, answer_facts: dict[str, Any], *, lang: Literal["en", "it"] = "en", question: str = ""
) -> dict[str, Any]:
    """Check a text written from facts: the numbers of ``text`` that ``answer_facts`` do not give.

    ``answer_facts`` is the dict :func:`fires_in_area`, :func:`event_facts`,
    :func:`trust_at` or :func:`detection_odds` returned. An empty
    ``not_in_facts`` means every number was found (to the decimals written),
    not that each is said of the right fact.
    """
    unfound = check_text(text, answer_facts, lang=lang, question=question)
    return {
        "faithful": not unfound,
        "not_in_facts": unfound,
        "note": "Only the numbers are checked: a number said of the wrong fact, or a null "
        "written as 0, may still pass. Reread those against the facts.",
    }


def detection_odds(area_ha: float, *, period: str = LATEST) -> dict[str, Any]:
    """How often FIRMS (VIIRS S-NPP) saw an Italian fire of ``area_ha`` hectares, with counts.

    :func:`firms_client.facts.seen`: measured on EFFIS burnt areas. Use it
    before saying anything about a fire FIRMS did not see.
    """
    return facts.seen(area_ha, period=period)


def export_directory() -> Path:
    """``FIRMS_EXPORT_DIR`` if set, else ``exports`` in the data directory."""
    if configured := os.environ.get(ENV_EXPORT_DIR, "").strip():
        return Path(configured).expanduser()
    return default_directory() / "exports"


def _not_published(product: str, year: int, country: str) -> str:
    first = _PRODUCTS[product].first_year
    return (
        f"no {product} archive for {country} in {year}: {product} runs from {first} to last "
        "year, and the country must be its English name as FIRMS writes it, with "
        "underscores (Italy, United_States, Bosnia_and_Herzegovina)"
    )


def _radius(product: str) -> float:
    return 2000.0 if product == "modis" else 750.0
