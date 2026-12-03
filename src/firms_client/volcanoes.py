"""Active volcanoes: lava and vents are hot, and FIRMS does not always say so.

FIRMS labels a detection ``type`` 1 (active volcano) only close to the
summit: on Etna, in the Italian VIIRS archive of 2012-2025, ``type`` 1 stops
at 4 km from the summit, and ``type`` 0 (vegetation fire) starts at 2-3 km. A
lava flow runs further: the one of February 2025 reached 5.2 km, and 41 of
its 94 detections are ``type`` 0 (benchmark case ``etna``). The rule here
is plain: a detection within :data:`VOLCANO_RADIUS_KM` of the summit of an
active volcano is *volcanic*, whatever its ``type``.

The list (``data/volcanoes.csv``, 174 volcanoes) is every volcano with a
known eruption in 2012 or later, the first year of the VIIRS archives, from
the Smithsonian Global Volcanism Program: *Volcanoes of the World*, Holocene
volcano list, read from its public WFS layer
``GVP-VOTW:Smithsonian_VOTW_Holocene_Volcanoes`` on 2026-12-03 (the service
declares no access constraints and no fees; cite it as "Global Volcanism
Program, Smithsonian Institution, Volcanoes of the World,
https://volcano.si.edu"). Only names, numbers and positions are kept.
``tools/build_volcanoes.py`` builds it again. In Italy it holds Etna and
Stromboli. Vesuvius (last eruption 1944) is not there, and must not be: within
8 km of its summit the archives hold 543 ``type`` 0 detections, 369 of them
in July 2017 and August 2025, and 4 more that FIRMS labelled ``type`` 1 (a
rule around the cells the archives label ``type`` 1 would mask most of them).

**Why 8 km.** Measured on Etna, 2012-2025: 80 % of Italy's ``type`` 0
detections fall in June-September, the fire season. Within 8 km of Etna's
summit, 33 % do (157 of 473): they burn all year round, as lava does, not
in the fire season. In every 1-km ring from 3 to 9 km the June-September
share stays at or below 45 %; it is 51 % between 9 and 10 km, and 75-92 %
in the rings from 10 to 15 km, where the flanks burn as Italy does. A
radius of 8 km covers the 2025 flow with 2.8 km to spare; beyond it, a fire
on the flanks is left alone. The price, within 8 km: 157 June-September
detections in 14 years that may include real wildfires. The radius is
measured on Etna only: on a small volcano island (Stromboli is about 3 km
across) the whole island is within it.
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

#: Detections closer than this to the summit of an active volcano are volcanic (see the module).
VOLCANO_RADIUS_KM = 8.0
#: The source of :func:`active_volcanoes`, for facts and notes.
VOLCANO_SOURCE = "Global Volcanism Program, Smithsonian Institution: Volcanoes of the World"

_EARTH_RADIUS_KM = 6371.0
_KM_PER_DEGREE = 111.32


@dataclass(frozen=True, slots=True)
class Volcano:
    """An active volcano: its GVP number, name, country and summit."""

    number: int
    name: str
    country: str
    latitude: float
    longitude: float
    last_eruption: int


@dataclass(frozen=True, slots=True)
class NearVolcano:
    """The active volcano a position is near, and how far from its summit."""

    volcano: Volcano
    distance_km: float

    def describe(self) -> str:
        """``near an active volcano (Etna, 4.2 km from the summit)``."""
        return (
            f"near an active volcano ({self.volcano.name}, "
            f"{self.distance_km:.1f} km from the summit)"
        )

    def as_dict(self) -> dict[str, object]:
        """JSON-ready."""
        return {
            "name": self.volcano.name,
            "country": self.volcano.country,
            "gvp_number": self.volcano.number,
            "distance_km": round(self.distance_km, 1),
            "source": VOLCANO_SOURCE,
        }


@cache
def active_volcanoes() -> tuple[Volcano, ...]:
    """The shipped list (``data/volcanoes.csv``): volcanoes with an eruption since 2012."""
    text = files("firms_client").joinpath("data", "volcanoes.csv").read_text(encoding="utf-8")
    lines = (line for line in io.StringIO(text) if not line.startswith("#"))
    return tuple(
        Volcano(
            number=int(row["number"]),
            name=row["name"],
            country=row["country"],
            latitude=float(row["latitude"]),
            longitude=float(row["longitude"]),
            last_eruption=int(row["last_eruption"]),
        )
        for row in csv.DictReader(lines)
    )


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


@cache
def _by_degree(volcanoes: tuple[Volcano, ...]) -> dict[int, tuple[Volcano, ...]]:
    rows: dict[int, list[Volcano]] = {}
    for v in volcanoes:
        rows.setdefault(math.floor(v.latitude), []).append(v)
    return {k: tuple(v) for k, v in rows.items()}


def near_volcano(
    latitude: float,
    longitude: float,
    *,
    radius_km: float = VOLCANO_RADIUS_KM,
    volcanoes: tuple[Volcano, ...] | None = None,
) -> NearVolcano | None:
    """The nearest active volcano within ``radius_km`` of the position, or ``None``."""
    found = volcanoes if volcanoes is not None else active_volcanoes()
    rows = _by_degree(found)
    reach = math.ceil(radius_km / _KM_PER_DEGREE)
    band = math.floor(latitude)
    best: NearVolcano | None = None
    for lat in range(band - reach, band + reach + 1):
        for v in rows.get(lat, ()):
            d = _km(latitude, longitude, v.latitude, v.longitude)
            if d <= radius_km and (best is None or d < best.distance_km):
                best = NearVolcano(v, d)
    return best


__all__ = [
    "VOLCANO_RADIUS_KM",
    "VOLCANO_SOURCE",
    "NearVolcano",
    "Volcano",
    "active_volcanoes",
    "near_volcano",
]
