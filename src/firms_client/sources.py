"""Where FIRMS publishes hotspots, and what needs a key.

**Per-country archives, open.** The download portal asks for an Earthdata
login and delivers by e-mail, but FIRMS also serves static yearly CSVs per
country, with no account::

    https://firms.modaps.eosdis.nasa.gov/data/country/{product}/{year}/{product}_{year}_{country}.csv

Checked on 2026-11-03 for Italy: ``modis`` from 2000 and ``viirs-snpp`` from
2012, both up to 2025; ``viirs-noaa20`` and ``viirs-noaa21`` are not
published per country at all. A year not (yet) published answers 404 with a
JSON body. The archives are standard processing (SP) and carry ``type``.

**Area API, with a MAP_KEY.** Near-real-time detections over a bbox, free
key from https://firms.modaps.eosdis.nasa.gov/api/map_key/::

    https://firms.modaps.eosdis.nasa.gov/api/area/csv/{MAP_KEY}/{SOURCE}/{w,s,e,n}/{days}[/{YYYY-MM-DD}]

``days`` is 1 to 5. Without a date it is the last ``days`` days up to
today; with a date it runs **forward** from it: ``DATE .. DATE + days - 1``.
The ``*_SP`` sources are standard processing, months behind but complete,
and carry ``type``; the ``*_NRT`` sources do not (checked on 2026-12-03).
A bad key or source is HTTP 400 with plain text (``Invalid MAP_KEY.``).
A key allows 5,000 transactions per 10 minutes, and a request costs two for
each day asked, whatever the bbox (a 5-day request: 10).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import PurePath

from limen_common import BBox as BBox

ARCHIVE_BASE = "https://firms.modaps.eosdis.nasa.gov/data/country"
AREA_API_BASE = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"

#: Near-real-time area API sources, about 3 hours behind the overpass.
NRT_SOURCES = ("VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT", "MODIS_NRT")

#: Standard-processing area API sources, months behind but complete.
SP_SOURCES = ("VIIRS_SNPP_SP", "VIIRS_NOAA20_SP", "VIIRS_NOAA21_SP", "MODIS_SP")

#: The most days the area API returns in one request.
MAX_AREA_DAYS = 5

#: A box (west, south, east, north) in WGS84 degrees: a plain 4-tuple, or the
#: :class:`limen_common.BBox` every Limen library shares (:data:`BBox`, a named
#: tuple: ``west``, ``south``, ``east``, ``north``). Every function here takes
#: either; the ones that make a box return a ``BBox``.
BoxLike = BBox | tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class ArchiveProduct:
    """A product published as per-country yearly archives."""

    slug: str
    first_year: int

    @property
    def sp_source(self) -> str:
        """The area API source of the same data: ``MODIS_SP``, ``VIIRS_SNPP_SP``.

        The country archives are standard processing: stored next to
        near-real-time rows, this name keeps the two products apart.
        """
        return f"{self.slug.upper().replace('-', '_')}_SP"


MODIS = ArchiveProduct(slug="modis", first_year=2000)
VIIRS_SNPP = ArchiveProduct(slug="viirs-snpp", first_year=2012)
ARCHIVE_PRODUCTS = (MODIS, VIIRS_SNPP)


def archive_filename(product: ArchiveProduct, year: int, country: str) -> str:
    """The name FIRMS gives the yearly CSV: ``viirs-snpp_2025_Italy.csv``."""
    return f"{product.slug}_{year}_{country}.csv"


def archive_url(product: ArchiveProduct, year: int, country: str) -> str:
    """The yearly CSV of ``country`` (English name, as FIRMS writes it: ``Italy``)."""
    return f"{ARCHIVE_BASE}/{product.slug}/{year}/{archive_filename(product, year, country)}"


def archive_years(product: ArchiveProduct, *, until: int, first: int | None = None) -> list[int]:
    """The years worth asking for, from the product's first (or ``first``, if later)."""
    start = product.first_year if first is None else max(first, product.first_year)
    return list(range(start, until + 1))


def last_archive_year(today: date) -> int:
    """The last year worth asking the archives for: the year before ``today``.

    The current year is not in the country archives; the area API covers it.
    FIRMS may publish last year late: :func:`~firms_client.latest_archive`
    asks the service what is really there. ``today`` is yours to pass: the
    library does not read the clock.
    """
    return today.year - 1


def resolve_last_year(last_year: int | None, today: date | None, what: str) -> int:
    """``last_year``, else :func:`last_archive_year` of ``today``.

    :class:`ValueError` when both are ``None``: the library does not read the
    clock, so a default of "last year" needs the day it is said on. ``what``
    names the function in the message.
    """
    if last_year is not None:
        return last_year
    if today is None:
        raise ValueError(
            f"{what} needs last_year or today (e.g. today=date.today()): "
            "firms-client does not read the clock"
        )
    return last_archive_year(today)


def archive_years_complete(wanted: Iterable[int], found: Iterable[int]) -> bool:
    """True when no year of ``wanted`` is missing from ``found``, but at most the last.

    The last year may not be published yet, and what is built without it is
    whole. Any other missing year is a download that failed: what is built
    from the rest (a static mask) is not worth keeping for a year.
    """
    years = set(wanted)
    return not years or years - set(found) <= {max(years)}


def archive_product_of(filename: str) -> ArchiveProduct | None:
    """The product of an archive file, from its name: ``viirs-snpp_2025_Italy.csv``.

    A yearly CSV does not say which product it is; its name does. ``None``
    when the name starts with no product's slug.
    """
    name = PurePath(filename).name.lower()
    return next((p for p in ARCHIVE_PRODUCTS if name.startswith(p.slug)), None)


def area_url(
    map_key: str,
    source: str,
    bbox: BoxLike,
    *,
    days: int = 1,
    on_date: date | None = None,
    base: str = AREA_API_BASE,
) -> str:
    """The area API URL.

    Without ``on_date``, the last ``days`` days up to today; with it, the
    ``days`` days starting on ``on_date``. ``days`` is 1 to 5. ``base`` is the
    area API's root, for a proxy or a mirror.
    """
    if not 1 <= days <= MAX_AREA_DAYS:
        raise ValueError(f"days must be 1 to {MAX_AREA_DAYS}, got {days}")
    area = ",".join(f"{c:g}" for c in bbox)
    url = f"{base.rstrip('/')}/{map_key}/{source}/{area}/{days}"
    return f"{url}/{on_date.isoformat()}" if on_date is not None else url


def area_windows(start: date, end: date) -> list[tuple[date, int]]:
    """``(on_date, days)`` pairs covering ``start`` to ``end``, both included."""
    if end < start:
        raise ValueError(f"end {end} is before start {start}")
    windows = []
    day = start
    while day <= end:
        days = min(MAX_AREA_DAYS, (end - day).days + 1)
        windows.append((day, days))
        day += timedelta(days=days)
    return windows
