"""Training sets: one row per grid cell per day, with the days FIRMS could not see.

:func:`build_training_set` turns detections into the table a fire-risk or
burnt-area model is trained on: for every cell of a grid and every day of a
period, whether FIRMS saw a vegetation fire there. It builds the table and
trains nothing; the weather (ERA5), the vegetation (NDVI) and the model are
the user's.

Each row has:

* ``cell_id``, ``lat``, ``lon``: the cell and its centre (degrees);
* ``date``: the day (UTC, the day of ``acq_date``);
* ``fire``: ``1`` when at least one vegetation-fire detection fell in the
  cell that day, ``0`` when none did, ``None`` when the day is not observed;
* ``detections``: how many, ``None`` when not observed;
* ``frp_mw_sum``: their summed fire radiative power, MW; ``0.0`` on an
  observed day with no detection, ``None`` when not observed or when no
  detection carried an FRP;
* ``observed``: see below;
* ``kind``, only with a land cover: the :func:`~firms_client.classify_burning`
  kind of the fire event the detections belong to (``wildfire``,
  ``crop_burning``, …), ``None`` with no fire.

**The presence-only trap.** FIRMS lists what it saw, never what it did not
see. A table that writes ``0`` wherever no detection fell teaches a model
that a day with no data had no fire. Here a cell-day is **observed** when
all three of these hold, and only then is ``fire`` ``0`` or ``1``:

1. the day is on or after the product's first day in FIRMS
   (:data:`FIRST_DAY`: VIIRS S-NPP from 20 January 2012);
2. the missing-data table of FIRMS (:func:`~firms_client.missing_days`,
   passed as ``missing``) does not list the day for every satellite of the
   product (:data:`PRODUCT_SATELLITES`; MODIS is missing only when Terra
   and Aqua both are). VIIRS S-NPP has no data, for example, from 27 July to
   10 August 2022;
3. the product passes over the cell's latitude every day
   (:data:`DAILY_FROM_LATITUDE`). The VIIRS swath, about 3,040 km, is wider
   than the gap between two orbits at the equator, about 2,820 km: VIIRS
   sees every place every day. The MODIS swath, 2,330 km, is narrower than
   its 2,750 km gap below 32.2° of latitude, where some days have no
   overpass; the library computes no orbits, so it cannot say which, and
   those cell-days are not observed.

Unobserved cell-days stay in the table, with ``observed`` ``False`` and
``fire``, ``detections`` and ``frp_mw_sum`` ``None``: drop them, or model
them, but do not read them as no fire.

What ``observed`` does **not** know, and does not pretend to:

* **clouds** and thick smoke over the cell that day: FIRMS publishes no
  cloud mask, so an observed day under cloud reads as no fire;
* small and short fires: an observed ``0`` is "no fire FIRMS could detect",
  and :func:`~firms_client.seen` says how often it sees a fire of each size
  (in Italy 2022-2025, VIIRS S-NPP saw 58 % of the fires of 30 to 100 ha);
* whether ``rows`` cover the whole period: a year you did not pass reads
  as a year of no fires. Pass every archive of the period.

Without ``missing`` the outages are not known, and condition 2 is not
checked: pass it (the CLI always does).

**What is counted.** Vegetation fires only (``type`` 0); rows with no
``type`` (the area API) only with ``include_untyped``. With a static mask
(:func:`~firms_client.fetch_static_mask`), detections at its static sources
are dropped as well, the ``persistent`` ones FIRMS types 0 included: a
steelworks is not a fire. Filter the confidence first, with
:func:`~firms_client.select` (``vegetation_only=False``).

The table is a generator: a country over fourteen years is millions of
rows, and :func:`write_training_csv` streams them to a file with the
standard library alone. For pandas, read the CSV back
(``pd.read_csv(path, parse_dates=["date"])``).
"""

from __future__ import annotations

import csv
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Final, TextIO

from firms_client.cells import DegreeGrid, Grid, LaeaGrid, laea
from firms_client.events import cluster
from firms_client.hotspots import OFFSHORE, VEGETATION_FIRE, Hotspot
from firms_client.sources import VIIRS_SNPP, ArchiveProduct, BoxLike

if TYPE_CHECKING:
    from firms_client.landcover import BurningRules, LandCover
    from firms_client.mask import StaticMask
    from firms_client.service import MissingDays

#: The columns of a training set, in order; ``kind`` follows with a land cover.
TRAINING_COLUMNS: Final = (
    "cell_id",
    "lat",
    "lon",
    "date",
    "fire",
    "detections",
    "frp_mw_sum",
    "observed",
)

#: The first day of each archive product in FIRMS.
FIRST_DAY: Final = {"viirs-snpp": date(2012, 1, 20), "modis": date(2000, 11, 1)}

#: The satellites of each product, as :class:`~firms_client.MissingDays` names them.
PRODUCT_SATELLITES: Final = {
    "viirs-snpp": ("VIIRS_SNPP",),
    "modis": ("MODIS_TERRA", "MODIS_AQUA"),
}

#: From this absolute latitude up the product's swaths overlap: an overpass every day.
DAILY_FROM_LATITUDE: Final = {"viirs-snpp": 0.0, "modis": 32.2}


@dataclass(frozen=True, slots=True)
class TrainingBalance:
    """How many rows of a training set are fire, no fire and not observed."""

    rows: int = 0
    fire: int = 0
    no_fire: int = 0
    not_observed: int = 0

    @classmethod
    def of(cls, rows: Iterable[dict[str, Any]]) -> TrainingBalance:
        """The balance of a training set, by its ``fire`` column."""
        counts = Counter(row["fire"] for row in rows)
        return cls(counts.total(), counts[1], counts[0], counts[None])

    def as_dict(self) -> dict[str, int]:
        """JSON-ready."""
        return {
            "rows": self.rows,
            "fire": self.fire,
            "no_fire": self.no_fire,
            "not_observed": self.not_observed,
        }

    def describe(self) -> str:
        """One line, with the shares of the rows."""
        if not self.rows:
            return "0 rows"

        def pct(n: int) -> str:
            return f"{100 * n / self.rows:.3g}%"

        return (
            f"{self.rows:,} rows: fire {self.fire:,} ({pct(self.fire)}), "
            f"no fire {self.no_fire:,} ({pct(self.no_fire)}), "
            f"not observed {self.not_observed:,} ({pct(self.not_observed)})"
        )


def day_observed(
    day: date,
    latitude: float,
    *,
    product: ArchiveProduct = VIIRS_SNPP,
    missing: MissingDays | None = None,
) -> bool:
    """Whether ``product`` could see a place at ``latitude`` on ``day``; see the module.

    Clouds are not known: ``True`` means there was data and an overpass,
    not a clear sky.
    """
    return _has_data(day, product, missing) and _daily(latitude, product)


def _has_data(day: date, product: ArchiveProduct, missing: MissingDays | None) -> bool:
    if day < FIRST_DAY[product.slug]:
        return False
    if missing is None:
        return True
    return not all(missing.missing(sat, day) for sat in PRODUCT_SATELLITES[product.slug])


def _daily(latitude: float, product: ArchiveProduct) -> bool:
    return abs(latitude) >= DAILY_FROM_LATITUDE[product.slug]


def grid_cells[C: Hashable](grid: Grid[C], bbox: BoxLike) -> list[C]:
    """The cells of ``grid`` whose centre is inside ``bbox`` (west, south, east, north).

    For :class:`~firms_client.LaeaGrid` and :class:`~firms_client.DegreeGrid`;
    for another grid, list its cells yourself.
    """
    west, south, east, north = bbox
    if west >= east or south >= north:
        raise ValueError("bbox is west,south,east,north with west < east and south < north")
    if isinstance(grid, LaeaGrid):
        steps = 200
        edge = [
            point
            for i in range(steps + 1)
            for point in (
                (south + (north - south) * i / steps, west),
                (south + (north - south) * i / steps, east),
                (south, west + (east - west) * i / steps),
                (north, west + (east - west) * i / steps),
            )
        ]
        xy = [laea(lat, lon) for lat, lon in edge]
        size, (x0, y0) = grid.size_m, grid.origin
        rows = range(
            math.floor((min(y for _, y in xy) - y0) / size) - 1,
            math.floor((max(y for _, y in xy) - y0) / size) + 2,
        )
        cols = range(
            math.floor((min(x for x, _ in xy) - x0) / size) - 1,
            math.floor((max(x for x, _ in xy) - x0) / size) + 2,
        )
        candidates: list[Any] = [(r, c) for r in rows for c in cols]
    elif isinstance(grid, DegreeGrid):
        candidates = [
            (i, j)
            for i in range(math.floor(south / grid.step), math.floor(north / grid.step) + 1)
            for j in range(math.floor(west / grid.step), math.floor(east / grid.step) + 1)
        ]
    else:
        raise TypeError("grid_cells knows LaeaGrid and DegreeGrid: pass cells= for another grid")
    out: list[C] = []
    for cell in candidates:
        lat, lon = grid.centre(cell)
        if south <= lat <= north and west <= lon <= east:
            out.append(cell)
    return out


def footprint[C: Hashable](rows: Iterable[Hotspot], grid: Grid[C]) -> list[C]:
    """The cells of ``grid`` holding a detection of ``rows`` that is not offshore, sorted.

    The cells a country archive covers, when no boundary is at hand: FIRMS
    cuts each archive at the country's border, so over many years its
    detections of every type draw the country. It is a footprint, not the
    border: a cell of the country with no detection in all those years (a
    glacier, a lake) is left out. Offshore detections (``type`` 3, gas
    platforms) would add cells at sea.
    """
    found = {
        cell
        for h in rows
        if h.detection_type != OFFSHORE
        and (cell := grid.cell_of(h.latitude, h.longitude)) is not None
    }
    return sorted(found)  # type: ignore[type-var]


def default_cell_id(grid: Grid[Any], cell: Hashable) -> str:
    """The EEA code of a whole-km :class:`~firms_client.LaeaGrid` cell, else ``row_col``."""
    if isinstance(grid, LaeaGrid):
        try:
            return grid.code(cell)  # type: ignore[arg-type]
        except ValueError:
            pass
    if isinstance(cell, tuple):
        return "_".join(str(part) for part in cell)
    return str(cell)


def _kinds(
    fires: list[Hotspot],
    land: LandCover,
    rules: BurningRules | None,
    radius_m: float,
    gap_days: int,
) -> dict[int, str]:
    """The classify_burning kind of each detection's event, by the detection's id()."""
    from firms_client.landcover import classify_burning

    out: dict[int, str] = {}
    for event in cluster(fires, radius_m=radius_m, gap_days=gap_days):
        kind = classify_burning(event, land, rules).kind
        out.update((id(h), kind) for h in event.hotspots)
    return out


def build_training_set[C: Hashable](
    rows: Iterable[Hotspot],
    *,
    grid: Grid[C],
    start: date,
    end: date,
    bbox: BoxLike | None = None,
    cells: Iterable[C] | None = None,
    mask: StaticMask | None = None,
    missing: MissingDays | None = None,
    land: LandCover | None = None,
    product: ArchiveProduct = VIIRS_SNPP,
    include_untyped: bool = False,
    cell_id: Callable[[C], str] | None = None,
    rules: BurningRules | None = None,
    event_radius_m: float = 750.0,
    event_gap_days: int = 1,
) -> Iterator[dict[str, Any]]:
    """A gridded daily table: one row per cell per day, ``start`` to ``end`` included.

    The cells are those of ``grid`` with their centre in ``bbox``
    (:func:`grid_cells`), or ``cells``: one of the two. Rows come day by
    day, cells in sorted order within a day, with :data:`TRAINING_COLUMNS`
    (and ``kind`` when ``land`` is given). ``observed``, the mask and what
    is counted: see the module. ``cell_id`` names a cell (default
    :func:`default_cell_id`). With ``land``, detections are grouped into
    events by :func:`~firms_client.cluster` (``event_radius_m``,
    ``event_gap_days``) and each event is classified by
    :func:`~firms_client.classify_burning` with ``rules``.
    """
    if end < start:
        raise ValueError(f"end {end} is before start {start}")
    if (bbox is None) == (cells is None):
        raise ValueError("pass bbox or cells, one of the two")
    chosen = sorted(set(grid_cells(grid, bbox) if bbox is not None else cells or ()))  # type: ignore[type-var]
    wanted = set(chosen)

    fires: list[tuple[C, Hotspot]] = []
    for h in rows:
        kind = h.detection_type
        if kind != VEGETATION_FIRE and not (kind is None and include_untyped):
            continue
        if not start <= h.acq_date <= end:
            continue
        if mask is not None and mask.verdict(h) is not None:
            continue
        cell = grid.cell_of(h.latitude, h.longitude)
        if cell is not None and cell in wanted:
            fires.append((cell, h))

    kind_of = (
        _kinds([h for _, h in fires], land, rules, event_radius_m, event_gap_days)
        if land is not None
        else {}
    )
    # day -> cell -> [detections, frp sum, detections with an frp, kinds]
    seen: dict[date, dict[C, tuple[int, float, int, Counter[str]]]] = defaultdict(dict)
    for cell, h in fires:
        n, frp, with_frp, kinds = seen[h.acq_date].get(cell, (0, 0.0, 0, Counter()))
        if h.frp_mw is not None:
            frp, with_frp = frp + h.frp_mw, with_frp + 1
        if id(h) in kind_of:
            kinds[kind_of[id(h)]] += 1
        seen[h.acq_date][cell] = (n + 1, frp, with_frp, kinds)

    name = cell_id or (lambda c: default_cell_id(grid, c))
    placed = []
    for cell in chosen:
        lat, lon = grid.centre(cell)
        placed.append((cell, name(cell), round(lat, 5), round(lon, 5), _daily(lat, product)))

    day = start
    while day <= end:
        today = seen.get(day, {})
        has_data = _has_data(day, product, missing)
        for cell, ident, lat, lon, daily in placed:
            row: dict[str, Any] = {"cell_id": ident, "lat": lat, "lon": lon, "date": day}
            found = today.get(cell)
            if not (has_data and daily):
                row.update(fire=None, detections=None, frp_mw_sum=None, observed=False)
                fire_kind = None
            elif found is None:
                row.update(fire=0, detections=0, frp_mw_sum=0.0, observed=True)
                fire_kind = None
            else:
                n, frp, with_frp, kinds = found
                frp_sum = round(frp, 3) if with_frp else None
                row.update(fire=1, detections=n, frp_mw_sum=frp_sum, observed=True)
                fire_kind = max(sorted(kinds), key=lambda k: kinds[k]) if kinds else None
            if land is not None:
                row["kind"] = fire_kind
            yield row
        day += timedelta(days=1)


def write_training_csv(rows: Iterable[dict[str, Any]], out: TextIO) -> TrainingBalance:
    """Stream a training set to ``out`` as CSV, row by row; returns its balance.

    ``None`` is an empty field (not measured), booleans are ``True`` and
    ``False``, dates ISO. The header is :data:`TRAINING_COLUMNS`, with
    ``kind`` when the rows have it.
    """
    counts: Counter[int | None] = Counter()
    writer: csv.DictWriter[str] | None = None
    for row in rows:
        if writer is None:
            columns = [*TRAINING_COLUMNS, *(["kind"] if "kind" in row else [])]
            writer = csv.DictWriter(out, fieldnames=columns, lineterminator="\n")
            writer.writeheader()
        writer.writerow(row)
        counts[row["fire"]] += 1
    if writer is None:
        csv.writer(out, lineterminator="\n").writerow(TRAINING_COLUMNS)
    return TrainingBalance(counts.total(), counts[1], counts[0], counts[None])
