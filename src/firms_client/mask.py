"""A static-source mask, learned from the archives, for rows that have no ``type``.

The yearly archives say what every detection was (``type``); the area API,
the one used for alerts, does not. But steelworks, refineries, flares and
volcanoes do not move. :func:`build_static_mask` learns, cell by cell, what
the archives saw there, and :meth:`StaticMask.label` gives near-real-time
rows the ``type`` of the place they fall in.

A cell is *static* by one of two rules, and the mask says which:

* ``labelled``: most of the cell's archive detections carry FIRMS ``type``
  1, 2 or 3; the cell takes the most common of them. This transfers FIRMS's
  own judgement to the live data.
* ``persistent``: the cell burned on many days, in many years and in many
  months of the year, the way no vegetation does: a source FIRMS labels
  ``0``. It is labelled ``STATIC_LAND_SOURCE``.

A third rule is not learned: ``volcanic``. A position within
``MaskRules.volcano_km`` of the summit of an active volcano
(:mod:`firms_client.volcanoes`) is labelled ``ACTIVE_VOLCANO`` when its
own cell is not static. FIRMS labels only the summit of Etna
``type`` 1; the lava flow of February 2025 ran beyond the cells the
archives knew.

Everything else is left alone: a cell the archives never saw, or saw
burning like vegetation, keeps ``type`` ``None``. A hotspot falls in its own
0.01° cell; when that cell has too little history, a static neighbour
decides, since a pixel's position is only good to a few hundred metres.

Measured on Italy: see ``docs/evaluate_mask.py``.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from limen_common.http import RetryPolicy

from firms_client.client import default_directory, fetch_archive
from firms_client.hotspots import (
    ACTIVE_VOLCANO,
    OFFSHORE,
    STATIC_LAND_SOURCE,
    Hotspot,
    parse_csv,
)
from firms_client.sources import VIIRS_SNPP, ArchiveProduct, archive_years, resolve_last_year
from firms_client.summary import TYPE_NAMES
from firms_client.volcanoes import VOLCANO_RADIUS_KM, NearVolcano, near_volcano

if TYPE_CHECKING:
    import httpx

Reason = Literal["labelled", "persistent", "volcanic"]
Cell = tuple[int, int]

_FORMAT = 1


@dataclass(frozen=True, slots=True)
class CellVerdict:
    """Why a cell is static, and the history behind it.

    A ``volcanic`` verdict is not learned from the archives: its history is
    ``None`` (not measured) and ``volcano`` says which volcano, how far.
    """

    detection_type: int
    reason: Reason
    detections: int | None
    fire_days: int | None
    years: int | None
    months: int | None
    static_share: float | None
    volcano: NearVolcano | None = None

    def describe(self) -> str:
        """The verdict in words: ``active volcano: 1005 fire-days over 14 years …``."""
        if self.volcano is not None:
            return self.volcano.describe()
        name = TYPE_NAMES.get(self.detection_type, "static").replace("_", " ")
        return f"{name}: {self.fire_days} fire-days over {self.years} years in the archives"


@dataclass(frozen=True, slots=True)
class MaskRules:
    """The thresholds :func:`build_static_mask` applies; kept with the mask.

    ``volcano_km`` is applied when the mask is read (:meth:`StaticMask.verdict_at`),
    not learned; ``None`` turns the volcanic rule off.
    """

    cell_deg: float = 0.01
    min_detections: int = 3
    min_static_share: float = 0.5
    persistent_fire_days: int = 30
    persistent_years: int = 6
    persistent_months: int = 8
    volcano_km: float | None = VOLCANO_RADIUS_KM


@dataclass(frozen=True, slots=True)
class StaticMask:
    """Static cells and the rules that found them."""

    cells: dict[Cell, CellVerdict]
    rules: MaskRules = field(default_factory=MaskRules)
    known: frozenset[Cell] = frozenset()
    meta: dict[str, Any] = field(default_factory=dict)

    def cell_of(self, latitude: float, longitude: float) -> Cell:
        """The grid cell of a position."""
        size = self.rules.cell_deg
        return math.floor(latitude / size), math.floor(longitude / size)

    def verdict(self, h: Hotspot) -> CellVerdict | None:
        """The static verdict for a hotspot's position, or ``None``.

        Its own cell decides when it is static; then an active volcano
        within ``rules.volcano_km`` (``volcanic``); then, when the archives
        did not see the cell often enough, the most active static neighbour.
        """
        return self.verdict_at(h.latitude, h.longitude)

    def verdict_at(self, latitude: float, longitude: float) -> CellVerdict | None:
        """The static verdict for a position, by the rule of :meth:`verdict`."""
        y, x = self.cell_of(latitude, longitude)
        if (y, x) in self.cells:
            return self.cells[(y, x)]
        if self.rules.volcano_km is not None:
            near = near_volcano(latitude, longitude, radius_km=self.rules.volcano_km)
            if near is not None:
                return CellVerdict(ACTIVE_VOLCANO, "volcanic", None, None, None, None, None, near)
        if (y, x) in self.known:
            return None
        neighbours = [
            self.cells[c]
            for c in ((y + dy, x + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1))
            if c in self.cells
        ]
        return max(neighbours, key=lambda v: v.fire_days or 0, default=None)

    def label(
        self,
        hotspots: Iterable[Hotspot],
        *,
        overwrite: bool = False,
        spare_frp_mw: float | None = None,
    ) -> list[Hotspot]:
        """The hotspots, with the ``type`` of the static cells they fall in.

        Only rows without ``type`` change, unless ``overwrite``. With
        ``spare_frp_mw``, a detection at least that strong keeps its
        ``type``: a wildfire next to a factory should not be masked away.
        Then :func:`~firms_client.select` drops what is static.
        """
        out = []
        for h in hotspots:
            if h.detection_type is not None and not overwrite:
                out.append(h)
                continue
            if spare_frp_mw is not None and h.frp_mw is not None and h.frp_mw >= spare_frp_mw:
                out.append(h)
                continue
            found = self.verdict(h)
            out.append(h if found is None else replace(h, detection_type=found.detection_type))
        return out

    def to_json(self) -> dict[str, Any]:
        """A JSON-ready form; :meth:`from_json` reads it back."""
        return {
            "format": _FORMAT,
            "rules": {k: getattr(self.rules, k) for k in MaskRules.__dataclass_fields__},
            "meta": self.meta,
            "cells": [
                [y, x, v.detection_type, v.reason, v.detections, v.fire_days, v.years, v.months,
                 v.static_share]
                for (y, x), v in sorted(self.cells.items())
            ],
            "known": sorted([y, x] for y, x in self.known),
        }  # fmt: skip

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StaticMask:
        """The mask :meth:`to_json` wrote."""
        if data.get("format") != _FORMAT:
            raise ValueError(f"unknown static mask format {data.get('format')!r}")
        cells = {
            (y, x): CellVerdict(kind, reason, n, days, years, months, share)
            for y, x, kind, reason, n, days, years, months, share in data["cells"]
        }
        return cls(
            cells=cells,
            rules=MaskRules(**data["rules"]),
            known=frozenset((y, x) for y, x in data["known"]),
            meta=dict(data.get("meta", {})),
        )

    def save(self, path: Path) -> Path:
        """Write the mask as JSON; returns ``path``."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_json(), separators=(",", ":")), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> StaticMask:
        """Read a mask :meth:`save` wrote."""
        return cls.from_json(json.loads(path.read_text(encoding="utf-8")))


def build_static_mask(
    hotspots: Iterable[Hotspot],
    rules: MaskRules | None = None,
    *,
    meta: dict[str, Any] | None = None,
) -> StaticMask:
    """Learn the static cells from archive rows (all of them, not :func:`select`-ed).

    Rows without ``type`` count for persistence but not for the labelled rule.
    """
    rules = rules or MaskRules()
    size = rules.cell_deg
    days: dict[Cell, set[date]] = defaultdict(set)
    kinds: dict[Cell, Counter[int | None]] = defaultdict(Counter)
    for h in hotspots:
        cell = (math.floor(h.latitude / size), math.floor(h.longitude / size))
        days[cell].add(h.acq_date)
        kinds[cell][h.detection_type] += 1

    cells: dict[Cell, CellVerdict] = {}
    known: set[Cell] = set()
    for cell, seen in days.items():
        counts = kinds[cell]
        n = sum(counts.values())
        if n < rules.min_detections:
            continue
        known.add(cell)
        typed = n - counts[None]
        static = Counter(
            {k: counts[k] for k in (ACTIVE_VOLCANO, STATIC_LAND_SOURCE, OFFSHORE) if counts[k]}
        )
        share = sum(static.values()) / typed if typed else 0.0
        years = len({d.year for d in seen})
        months = len({d.month for d in seen})
        history = (n, len(seen), years, months, round(share, 3))
        if typed and share >= rules.min_static_share:
            kind = static.most_common(1)[0][0]
            assert kind is not None
            cells[cell] = CellVerdict(kind, "labelled", *history)
        elif (
            len(seen) >= rules.persistent_fire_days
            and years >= rules.persistent_years
            and months >= rules.persistent_months
        ):
            cells[cell] = CellVerdict(STATIC_LAND_SOURCE, "persistent", *history)
    return StaticMask(cells=cells, rules=rules, known=frozenset(known), meta=dict(meta or {}))


def static_mask_filename(
    country: str, first: int, last: int, product: ArchiveProduct = VIIRS_SNPP
) -> str:
    """The name of a saved mask: ``static-mask_viirs-snpp_Italy_2012-2025.json``."""
    return f"static-mask_{product.slug}_{country}_{first}-{last}.json"


def static_mask_from_archives(
    texts: Mapping[int, str],
    *,
    country: str,
    product: ArchiveProduct = VIIRS_SNPP,
    rules: MaskRules | None = None,
) -> StaticMask:
    """The mask from yearly archive CSVs you already have, ``{year: text}``.

    What :func:`fetch_static_mask` builds, without the download: for an
    application that fetches the archives with its own HTTP layer. Save it
    only when :func:`~firms_client.archive_years_complete` says the years
    are all there.
    """
    rows = [h for year in sorted(texts) for h in parse_csv(texts[year])]
    meta = {
        "country": country,
        "product": product.slug,
        "years": sorted(texts),
        "detections": len(rows),
    }
    return build_static_mask(rows, rules, meta=meta)


async def fetch_static_mask(
    client: httpx.AsyncClient,
    country: str,
    *,
    product: ArchiveProduct = VIIRS_SNPP,
    first_year: int | None = None,
    last_year: int | None = None,
    rules: MaskRules | None = None,
    directory: Path | None = None,
    retry: RetryPolicy | None = None,
    today: date | None = None,
) -> StaticMask:
    """The mask of ``country`` from its archives, built once and saved next to them.

    Years default to the whole product up to the year before ``today``: pass
    ``last_year`` or ``today`` (:class:`ValueError` without either, since the
    library does not read the clock). The mask is saved as
    ``static-mask_{product}_{country}_{first}-{last}.json`` in the data
    directory and read from there afterwards; delete it to rebuild.
    """
    last = resolve_last_year(last_year, today, "fetch_static_mask")
    first = first_year if first_year is not None else product.first_year
    rules = rules or MaskRules()
    folder = directory or default_directory()
    path = folder / static_mask_filename(country, first, last, product)
    if path.exists():
        mask = StaticMask.load(path)
        if mask.rules == rules:
            return mask
    rows: list[Hotspot] = []
    years = []
    for year in archive_years(product, until=last):
        if year < first:
            continue
        found = await fetch_archive(client, product, year, country, folder, retry=retry)
        if found is not None:
            rows += found
            years.append(year)
    if not years:
        raise ValueError(f"no {product.slug} archive for {country} from {first} to {last}")
    meta = {"country": country, "product": product.slug, "years": years, "detections": len(rows)}
    mask = build_static_mask(rows, rules, meta=meta)
    mask.save(path)
    return mask
