"""Fill the data directory once, before it is needed: archives, mask, land cover.

The library reads lazily: an archive is downloaded the first time it is
asked for, the static mask is built the first time it is needed (from every
year of the archives, about 30 MB for Italy), and WorldCover is read from
its public bucket a block at a time. That suits a script or a notebook. A
server does better to do it all before its first request, and to work after
that without reaching NASA or ESA: :func:`sync` does exactly what the lazy
path would, in advance, and running it again costs nothing.

* the yearly archives of ``country``, for each product, from its first
  year (or ``first_year``) to last year;
* the static mask of the country, from those VIIRS S-NPP archives;
* with ``worldcover``, a local copy of ESA WorldCover over that box
  (:func:`~firms_client.landcover.save_worldcover`; the ``landcover`` extra).

It writes ``sync.json`` in the data directory: what is there, and when it
was synced (the ``now`` you pass: the library does not read the clock).
The current year is not in the archives; the near-real-time area API covers
it and is never cached.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from limen_common.http import RetryPolicy

from firms_client.client import default_directory, download_archive
from firms_client.mask import fetch_static_mask, static_mask_filename
from firms_client.sources import (
    VIIRS_SNPP,
    ArchiveProduct,
    BoxLike,
    archive_years,
    resolve_last_year,
)

#: The manifest :func:`sync` writes in the data directory.
MANIFEST = "sync.json"


@dataclass(slots=True)
class SyncReport:
    """What :func:`sync` left in the data directory."""

    country: str
    directory: str
    archives: dict[str, list[int]] = field(default_factory=dict)
    missing: dict[str, list[int]] = field(default_factory=dict)
    mask: str | None = None
    mask_cells: int = 0
    worldcover: list[str] = field(default_factory=list)
    worldcover_bbox: BoxLike | None = None
    #: When it was synced (ISO 8601, the ``now`` given to :func:`sync`); ``None`` if not said.
    synced: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """JSON-ready."""
        return asdict(self)


async def sync(
    client: httpx.AsyncClient,
    country: str,
    *,
    products: tuple[ArchiveProduct, ...] = (VIIRS_SNPP,),
    first_year: int | None = None,
    last_year: int | None = None,
    worldcover: BoxLike | None = None,
    directory: Path | None = None,
    retry: RetryPolicy | None = None,
    now: datetime | None = None,
) -> SyncReport:
    """Download what the library would read lazily, now; see the module.

    ``now`` is when this runs (e.g. ``datetime.now(UTC)``): the archives go up
    to the year before it, unless ``last_year`` says otherwise, and the
    manifest records it as ``synced``. Pass ``last_year`` or ``now``:
    :class:`ValueError` without either, since the library does not read the
    clock.
    """
    folder = directory or default_directory()
    if last_year is None and now is None:
        raise ValueError(
            "sync needs last_year or now (e.g. now=datetime.now(UTC)): "
            "firms-client does not read the clock"
        )
    last = resolve_last_year(last_year, now.date() if now else None, "sync")
    report = SyncReport(country=country, directory=str(folder))
    for product in products:
        for year in archive_years(product, until=last):
            if first_year is not None and year < first_year:
                continue
            path = await download_archive(client, product, year, country, folder, retry=retry)
            target = report.archives if path is not None else report.missing
            target.setdefault(product.slug, []).append(year)
    if VIIRS_SNPP in products and report.archives.get(VIIRS_SNPP.slug):
        mask = await fetch_static_mask(
            client,
            country,
            first_year=first_year,
            last_year=last,
            directory=folder,
            retry=retry,
        )
        first = first_year if first_year is not None else VIIRS_SNPP.first_year
        report.mask = str(folder / static_mask_filename(country, first, last))
        report.mask_cells = len(mask.cells)
    if worldcover is not None:
        from firms_client.landcover import save_worldcover

        files = await asyncio.to_thread(save_worldcover, worldcover, folder)
        report.worldcover = [str(f) for f in files]
        report.worldcover_bbox = worldcover
    report.synced = now.isoformat(timespec="seconds") if now is not None else None
    folder.mkdir(parents=True, exist_ok=True)
    (folder / MANIFEST).write_text(json.dumps(report.as_dict(), indent=2) + "\n")
    return report
