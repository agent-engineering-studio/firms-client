"""Crop burning or wildfire? What the land under an event is covered with.

``type`` 0 says *vegetation*, not *which* vegetation: stubble burnt on a
field after the harvest is ``type`` 0, and so is a forest fire. The land
cover tells them apart. For each event, :func:`event_land_cover` samples
the land cover around its hotspots (a window the size of a VIIRS pixel),
and :func:`classify_burning` applies a few explicit rules:

* ``wildfire``: mostly natural vegetation (trees, shrubs, grassland,
  wetland);
* ``crop_burning``: not mostly natural, a good share of cropland, and a
  small, short event;
* ``cropland_fire``: the same land but large or long: a field fire that
  grew, or one that may reach the vegetation around it;
* ``other``: mostly built-up or bare ground (landfills, quarries, industry
  the mask did not know);
* ``mixed``: none of the above;
* ``volcanic``: whatever the land, when at least half of the event's
  hotspots are near an active volcano (:mod:`firms_client.volcanoes`). On
  Etna WorldCover sees vegetation on the flanks, and the lava flow of
  February 2025 read as a wildfire, natural vegetation 86 %.

The rules say what the map says under the pixels, and the thresholds are
in :class:`BurningRules`. They were fitted on the EFFIS burnt areas of
Italy 2016-2020 and tested on 2021-2025 (``docs/validate_burning.py``):
``wildfire`` on natural land, precision 94.5 % and recall 98.5 %; a crop
kind on cropland, 62.5 % and 28.4 %, since WorldCover reads most of the
land CORINE calls agricultural (pastures, olive groves) as grassland or
trees. They say what land burnt, not why.

:class:`WorldCover` reads ESA WorldCover 10 m (2021, v200), open data under
CC BY 4.0, straight from its public bucket with HTTP range requests: only
the blocks under the hotspots are fetched, about half a second for each new
block. For thousands of events, download the whole tiles first
(:func:`~firms_client.download_worldcover`) and pass their directory as
``source``. It needs the ``landcover``
extra (``rasterio``); any object with a ``shares`` method will do instead.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol

from firms_client.client import default_directory
from firms_client.events import FireEvent
from firms_client.volcanoes import VOLCANO_RADIUS_KM, near_volcano

if TYPE_CHECKING:
    from rasterio.io import DatasetReader

#: ESA WorldCover classes.
WORLDCOVER_CLASSES = {
    10: "tree_cover",
    20: "shrubland",
    30: "grassland",
    40: "cropland",
    50: "built_up",
    60: "bare_sparse",
    70: "snow_ice",
    80: "water",
    90: "herbaceous_wetland",
    95: "mangroves",
    100: "moss_lichen",
}
NATURAL = frozenset({10, 20, 30, 90, 95, 100})
CROPLAND = 40
ARTIFICIAL = frozenset({50, 60})
#: Where no vegetation can burn.
NO_VEGETATION = frozenset({70, 80})

WORLDCOVER_URL = "https://esa-worldcover.s3.eu-central-1.amazonaws.com"
#: The folder of the data directory that holds a local copy (:func:`save_worldcover`).
WORLDCOVER_DIR = "worldcover"
#: Rows copied at a time by :func:`save_worldcover`.
_BLOCK_ROWS = 1024
WORLDCOVER_ATTRIBUTION = "© ESA WorldCover project 2021 / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium"  # noqa: E501

Kind = Literal["wildfire", "crop_burning", "cropland_fire", "other", "mixed", "volcanic", "unknown"]

_METRES_PER_DEGREE = 111_320.0


class LandCover(Protocol):
    """Anything that gives class shares around a position."""

    def shares(self, latitude: float, longitude: float, radius_m: float) -> dict[int, float]:
        """``{class: share}`` in the square of half-side ``radius_m`` around the position."""
        ...


@dataclass(frozen=True, slots=True)
class BurningRules:
    """The thresholds of :func:`classify_burning`.

    The defaults were chosen on the EFFIS burnt areas of Italy 2016-2020
    (``docs/validate_burning.py``); up to 0.12.0 they were 0.5, 0.7 and
    0.15. ``crop_natural_max`` 1.0 sets no limit of its own: land with
    ``natural_share`` of natural vegetation is a wildfire before the crop
    rule is tried.
    """

    natural_share: float = 0.6
    crop_share: float = 0.4
    crop_natural_max: float = 1.0
    crop_max_days: int = 2
    crop_max_hotspots: int = 15
    artificial_share: float = 0.5


@dataclass(frozen=True, slots=True)
class BurningVerdict:
    """What burned, by the land cover under an event."""

    kind: Kind
    reason: str
    shares: dict[str, float]
    sampled: int

    def as_dict(self) -> dict[str, Any]:
        """JSON-ready."""
        return {
            "kind": self.kind,
            "reason": self.reason,
            "land_cover": self.shares,
            "hotspots_sampled": self.sampled,
        }


def event_land_cover(
    event: FireEvent, land: LandCover, *, sample: int = 10, radius_m: float = 190.0
) -> tuple[dict[int, float], int]:
    """Mean class shares around up to ``sample`` of the event's hotspots, spread evenly.

    ``radius_m`` 190 is half a VIIRS pixel; use about 500 for MODIS. Returns
    the shares and how many hotspots were sampled (positions with no data,
    over the sea, are skipped).
    """
    rows = event.hotspots
    step = max(1, math.ceil(len(rows) / sample))
    total: dict[int, float] = {}
    sampled = 0
    for h in rows[::step][:sample]:
        found = land.shares(h.latitude, h.longitude, radius_m)
        if not found:
            continue
        sampled += 1
        for cls, share in found.items():
            total[cls] = total.get(cls, 0.0) + share
    if not sampled:
        return {}, 0
    return {cls: v / sampled for cls, v in total.items()}, sampled


def _pct(value: float) -> str:
    return f"{100 * value:.0f}%"


LandKind = Literal["natural", "cropland", "artificial", "mixed"]


def land_kind(shares: dict[int, float], rules: BurningRules | None = None) -> tuple[LandKind, str]:
    """What land class shares describe, by the rules of :func:`classify_burning`.

    ``natural`` (wildfire land), ``cropland``, ``artificial`` (built-up or
    bare) or ``mixed``, with the reason in words.
    """
    rules = rules or BurningRules()
    natural = sum(v for cls, v in shares.items() if cls in NATURAL)
    crop = shares.get(CROPLAND, 0.0)
    artificial = sum(v for cls, v in shares.items() if cls in ARTIFICIAL)
    if natural >= rules.natural_share:
        return "natural", f"natural vegetation {_pct(natural)}"
    if artificial >= rules.artificial_share:  # before the crop rule, which can ask for less
        return "artificial", f"built-up or bare ground {_pct(artificial)}"
    if crop >= rules.crop_share and natural <= rules.crop_natural_max:
        return "cropland", f"cropland {_pct(crop)}, natural vegetation {_pct(natural)}"
    return "mixed", f"cropland {_pct(crop)}, natural vegetation {_pct(natural)}"


def classify_burning(
    event: FireEvent,
    land: LandCover,
    rules: BurningRules | None = None,
    *,
    sample: int = 10,
    radius_m: float = 190.0,
    volcano_km: float | None = VOLCANO_RADIUS_KM,
) -> BurningVerdict:
    """Crop burning, wildfire or something else, by the land cover under ``event``.

    ``volcanic`` first: at least half of the hotspots within ``volcano_km``
    of an active volcano (``None`` turns the rule off).
    """
    rules = rules or BurningRules()
    shares, sampled = event_land_cover(event, land, sample=sample, radius_m=radius_m)
    named = {
        WORLDCOVER_CLASSES.get(cls, f"class_{cls}"): round(v, 3)
        for cls, v in sorted(shares.items(), key=lambda kv: -kv[1])
        if v >= 0.005
    }
    if volcano_km is not None:
        near = [
            n
            for n in (
                near_volcano(h.latitude, h.longitude, radius_km=volcano_km) for h in event.hotspots
            )
            if n is not None
        ]
        if near and len(near) >= len(event.hotspots) / 2:
            closest = min(near, key=lambda n: n.distance_km)
            share = len(near) / len(event.hotspots)
            reason = f"{_pct(share)} of the hotspots {closest.describe()}"
            return BurningVerdict("volcanic", reason, named, sampled)
    if not sampled:
        return BurningVerdict("unknown", "no land cover under the hotspots", named, 0)
    found, reason = land_kind(shares, rules)
    kind: Kind
    if found == "natural":
        kind = "wildfire"
    elif found == "cropland":
        small = event.days <= rules.crop_max_days and event.size <= rules.crop_max_hotspots
        kind = "crop_burning" if small else "cropland_fire"
        days = f"{event.days} day{'s' if event.days > 1 else ''}"
        reason = f"{reason}, {event.size} hotspots over {days}"
    elif found == "artificial":
        kind = "other"
    else:
        kind = "mixed"
    return BurningVerdict(kind, reason, named, sampled)


async def classify_burning_async(
    event: FireEvent,
    land: LandCover,
    rules: BurningRules | None = None,
    *,
    sample: int = 10,
    radius_m: float = 190.0,
) -> BurningVerdict:
    """:func:`classify_burning` in a worker thread (``asyncio.to_thread``), for async code.

    The reads of :class:`WorldCover` block (about 0.45 s for each new block
    of the bucket, about a millisecond on a local tile): awaiting this keeps
    the event loop free. Calls may be gathered on one :class:`WorldCover`,
    which reads one at a time; they gain no speed from it, only a loop that
    is not blocked.
    """
    return await asyncio.to_thread(
        classify_burning, event, land, rules, sample=sample, radius_m=radius_m
    )


class WorldCover:
    """ESA WorldCover 10 m, read in place from its public bucket (or a local copy).

    ``source`` is the bucket URL, or a local directory holding the tiles
    under the same names (``v200/2021/map/ESA_WorldCover_10m_2021_v200_N36E012_Map.tif``).
    Tiles are opened once and kept open; use it as a context manager, or
    call :meth:`close`. Reads are blocking; from async code use
    :func:`classify_burning_async`, or ``asyncio.to_thread``. One read runs
    at a time (a GDAL dataset is not safe across threads), so threads may
    share it. :func:`~firms_client.download_worldcover` fetches the whole
    tiles of a box into the data directory.
    """

    def __init__(self, source: str = WORLDCOVER_URL, *, year: int = 2021) -> None:
        if year not in (2020, 2021):
            raise ValueError("WorldCover exists for 2020 (v100) and 2021 (v200)")
        self.source = source.rstrip("/")
        self.year = year
        self.version = "v200" if year == 2021 else "v100"
        self._open: dict[str, DatasetReader | None] = {}
        self._env: Any = None
        self._lock = threading.Lock()

    @classmethod
    def synced(cls, directory: Path | None = None, *, year: int = 2021) -> WorldCover:
        """The local copy :func:`save_worldcover` made in the data directory, else the bucket."""
        local = (directory or default_directory()) / WORLDCOVER_DIR
        return cls(str(local) if local.is_dir() else WORLDCOVER_URL, year=year)

    @classmethod
    def local(cls, directory: Path | None = None, *, year: int = 2021) -> WorldCover | None:
        """The tiles in the data directory and nothing else; ``None`` when there is none.

        For a server that must not reach the bucket: unlike :meth:`synced`,
        it never falls back to it, and ``None`` is *not measured*. The tiles
        are those of :func:`~firms_client.init` or :func:`save_worldcover`,
        in ``worldcover/`` under ``directory``.
        """
        folder = (directory or default_directory()) / WORLDCOVER_DIR
        return cls(str(folder), year=year) if any(folder.rglob("*.tif")) else None

    def tile(self, latitude: float, longitude: float) -> str:
        """The tile file of a position: ``…_N36E012_Map.tif`` covers 36-39 N, 12-15 E."""
        south = math.floor(latitude / 3) * 3
        west = math.floor(longitude / 3) * 3
        ns = f"{'N' if south >= 0 else 'S'}{abs(south):02d}"
        ew = f"{'E' if west >= 0 else 'W'}{abs(west):03d}"
        name = f"ESA_WorldCover_10m_{self.year}_{self.version}_{ns}{ew}_Map.tif"
        return f"{self.source}/{self.version}/{self.year}/map/{name}"

    def shares(
        self, latitude: float, longitude: float, radius_m: float = 190.0
    ) -> dict[int, float]:
        """Class shares in the square around a position; ``{}`` where there is no tile or data."""
        with self._lock:
            return self._shares(latitude, longitude, radius_m)

    def _shares(self, latitude: float, longitude: float, radius_m: float) -> dict[int, float]:
        import numpy as np
        from rasterio.errors import WindowError
        from rasterio.windows import Window, from_bounds

        dataset = self._dataset(self.tile(latitude, longitude))
        if dataset is None:
            return {}
        dlat = radius_m / _METRES_PER_DEGREE
        dlon = dlat / max(math.cos(math.radians(latitude)), 0.01)
        window = from_bounds(
            longitude - dlon, latitude - dlat, longitude + dlon, latitude + dlat, dataset.transform
        )
        col0, row0 = math.floor(window.col_off), math.floor(window.row_off)
        col1 = math.ceil(window.col_off + window.width)
        row1 = math.ceil(window.row_off + window.height)
        try:  # whole pixels, outwards, inside the tile
            window = Window(col0, row0, col1 - col0, row1 - row0).intersection(
                Window(0, 0, dataset.width, dataset.height)
            )
        except WindowError:  # outside the tile
            return {}
        pixels = dataset.read(1, window=window)
        values, counts = np.unique(pixels[pixels > 0], return_counts=True)
        total = int(counts.sum())
        if not total:
            return {}
        return {int(v): int(n) / total for v, n in zip(values, counts, strict=True)}

    def _dataset(self, path: str) -> DatasetReader | None:
        if path in self._open:
            return self._open[path]
        import rasterio
        from rasterio.errors import RasterioIOError

        if self._env is None:
            self._env = rasterio.Env(
                GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
                GDAL_HTTP_MAX_RETRY="3",
                VSI_CACHE="TRUE",
            )
            self._env.__enter__()
        remote = path.startswith(("http://", "https://"))
        try:
            dataset: DatasetReader | None = rasterio.open(f"/vsicurl/{path}" if remote else path)
        except RasterioIOError:  # no tile: open sea, or outside the map
            dataset = None
        self._open[path] = dataset
        return dataset

    def close(self) -> None:
        """Close the open tiles."""
        with self._lock:
            for dataset in self._open.values():
                if dataset is not None:
                    dataset.close()
            self._open.clear()
            if self._env is not None:
                from rasterio.errors import EnvError

                # Opened in another thread (asyncio.to_thread): GDAL's environment is per thread.
                with contextlib.suppress(EnvError):
                    self._env.__exit__(None, None, None)
                self._env = None

    def __enter__(self) -> WorldCover:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def save_worldcover(
    bbox: tuple[float, float, float, float],
    directory: Path | None = None,
    *,
    year: int = 2021,
    source: str = WORLDCOVER_URL,
) -> list[Path]:
    """Copy WorldCover over ``bbox`` into ``directory/worldcover``, under the tiles' names.

    Then :meth:`WorldCover.synced` (or ``WorldCover(<that folder>)``) reads
    it without the network. One file per tile the box touches, cut to the
    box; a file that already covers its part is kept, so running it again
    costs nothing. Returns the files.
    """
    import rasterio
    from rasterio.windows import Window, from_bounds

    west, south, east, north = bbox
    if not (west < east and south < north):
        raise ValueError("bbox is west,south,east,north with west < east and south < north")
    land = WorldCover(source, year=year)
    out_root = (directory or default_directory()) / WORLDCOVER_DIR
    corners = range(math.floor(south / 3) * 3, math.ceil(north / 3) * 3, 3)
    columns = range(math.floor(west / 3) * 3, math.ceil(east / 3) * 3, 3)
    written: list[Path] = []
    for tile_south in corners:
        for tile_west in columns:
            part = (
                max(west, tile_west),
                max(south, tile_south),
                min(east, tile_west + 3),
                min(north, tile_south + 3),
            )
            path = land.tile(tile_south + 1.5, tile_west + 1.5)
            out = out_root / path.removeprefix(land.source + "/")
            if out.exists() and _covers(out, part):
                written.append(out)
                continue
            dataset = land._dataset(path)
            if dataset is None:  # open sea: no tile
                continue
            window = from_bounds(*part, dataset.transform).round_offsets().round_lengths()
            window = window.intersection(Window(0, 0, dataset.width, dataset.height))
            profile = {
                "driver": "GTiff",
                "height": window.height,
                "width": window.width,
                "count": 1,
                "dtype": "uint8",
                "crs": dataset.crs,
                "transform": dataset.window_transform(window),
                "nodata": 0,
                "compress": "deflate",
                "tiled": True,
            }
            out.parent.mkdir(parents=True, exist_ok=True)
            with rasterio.open(out, "w", **profile) as copy:
                for row in range(0, window.height, _BLOCK_ROWS):
                    rows = min(_BLOCK_ROWS, window.height - row)
                    block = Window(window.col_off, window.row_off + row, window.width, rows)
                    copy.write(
                        dataset.read(1, window=block), 1, window=Window(0, row, window.width, rows)
                    )
            written.append(out)
    land.close()
    return written


def _covers(path: Path, part: tuple[float, float, float, float]) -> bool:
    import rasterio

    with rasterio.open(path) as dataset:
        left, bottom, right, top = (float(v) for v in dataset.bounds)
        pixel = abs(float(dataset.transform.a))
    west, south, east, north = part
    return (
        left <= west + pixel
        and bottom <= south + pixel
        and right >= east - pixel
        and top >= north - pixel
    )
