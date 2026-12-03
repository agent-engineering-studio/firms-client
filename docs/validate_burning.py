"""Validate ``classify_burning`` against the EFFIS burnt areas: fit on old years, test on new.

    uv run python docs/validate_burning.py

The truth is the EFFIS burnt-area database (layer ``modis.ba.poly`` of
https://maps.effis.emergency.copernicus.eu/effis, © European Union,
1995-2025, CC BY 4.0, https://forest-fire.emergency.copernicus.eu/about-effis/data-license):
perimeters mapped from satellite images of the burnt area, not from FIRMS,
each with the CORINE shares of the land that burnt. A perimeter is *cropland*
when at least 90 % of it is agricultural (``AGRIAREAS``) and *natural* when
at least 90 % is natural (``BROADLEA``, ``CONIFER``, ``MIXED``, ``SCLEROPH``,
``TRANSIT``, ``OTHERNATLC``), the rule the benchmark cases were picked by;
the rest is left out. The event is the ``select()``-ed VIIRS S-NPP
detections of the Italian country archive (NASA FIRMS) inside the perimeter,
from the day before its first date to the day after its last (no detection:
not seen, left out); its land cover is ESA WorldCover 2021 v200 (CC BY 4.0),
read by :func:`firms_client.landcover.event_land_cover` as
``classify_burning`` reads it, and the rule is
:func:`firms_client.landcover.land_kind`, the one ``classify_burning`` uses.

A kind is right when ``wildfire`` falls on natural land and ``crop_burning``
or ``cropland_fire`` on cropland; ``mixed``, ``other`` and ``unknown`` say
nothing and count as a miss for recall, not against precision. Precision is
measured among the pure perimeters only, where the two kinds are about 9 to
1: it is not the precision on every event of a season.

The choice, written before the first run: a grid of ``natural_share``,
``crop_share``, ``crop_natural_max`` and of what WorldCover grassland counts
as (``natural``, as in the library; ``neutral``, neither; ``crop``, the
pastures CORINE calls agricultural), scored on the FIT years (2016-2020) by
the mean F1 of the two kinds, ties broken towards the rules of 0.12.0. The
first run showed that the best of that grid (grassland as crop) gives up 16
points of wildfire recall on the TEST years, so a second constraint was
added and is printed apart: wildfire recall on the FIT years at least 95 %.
Both picks and the rules of 0.12.0 are then scored on the TEST years
(2021-2025), which neither choice saw, and on the benchmark's EFFIS cases.

EFFIS says what land burnt, not why, and maps few fires under ~30 ha: a
small stubble fire has no open truth here. The perimeters (about 120 MB
for Italy), the archives and the land cover read for each perimeter are kept
in the data directory (``$DATA_ROOT/firms-client``), so a second run needs
no network.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import threading
import tomllib
from collections import Counter, defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx

from firms_client import (
    VIIRS_SNPP,
    BurningRules,
    FireEvent,
    Hotspot,
    RetryPolicy,
    WorldCover,
    default_directory,
    fetch_archive,
)
from firms_client import select as select_fires
from firms_client.landcover import event_land_cover, land_kind

EFFIS_WFS = "https://maps.effis.emergency.copernicus.eu/effis"
EFFIS_LAYER = "ms:modis.ba.poly"
BOX = (6.5, 36.5, 18.7, 47.2)  # Italy: west, south, east, north
NATURAL_CORINE = ("BROADLEA", "CONIFER", "MIXED", "SCLEROPH", "TRANSIT", "OTHERNATLC")
PURE = 90.0  # % of the perimeter
FIT, TEST = (2016, 2020), (2021, 2025)
CASES = Path(__file__).parents[1] / "benchmarks" / "cases.toml"
#: The defaults of firms-client 0.12.0, before this validation.
RULES_0_12 = BurningRules(natural_share=0.5, crop_share=0.7, crop_natural_max=0.15)
GRID = {
    "natural_share": (0.3, 0.4, 0.5, 0.6),
    "crop_share": (0.3, 0.4, 0.5, 0.6, 0.7),
    "crop_natural_max": (0.15, 0.25, 0.35, 0.5, 1.0),
    "grassland": ("natural", "neutral", "crop"),
}
GRASSLAND, CROPLAND, NOWHERE = 30, 40, 0
MIN_WILDFIRE_RECALL = 0.95


def inside(lon: float, lat: float, geometry: dict[str, Any]) -> bool:
    """Whether a point is inside a GeoJSON Polygon or MultiPolygon (even-odd rule)."""
    polygons = (
        [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    )
    hit = False
    for rings in polygons:
        for ring in rings:
            for (x0, y0), (x1, y1) in itertools.pairwise(ring):
                if (y0 > lat) != (y1 > lat) and lon < x0 + (lat - y0) * (x1 - x0) / (y1 - y0):
                    hit = not hit
    return hit


async def perimeters(client: httpx.AsyncClient, folder: Path) -> list[dict[str, Any]]:
    """The EFFIS perimeters over Italy's box, downloaded once into ``folder``."""
    path = folder / "effis-perimeters_Italy.json"
    if not path.exists():
        west, south, east, north = BOX
        response = await client.get(
            EFFIS_WFS,
            params={
                "service": "WFS",
                "version": "1.1.0",
                "request": "GetFeature",
                "typename": EFFIS_LAYER,
                "outputformat": "geojson",
                # WFS 1.1.0 with an EPSG URN: latitude first.
                "bbox": f"{south},{west},{north},{east},urn:ogc:def:crs:EPSG::4326",
                "maxfeatures": "100000",
            },
        )
        response.raise_for_status()
        folder.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
    features: list[dict[str, Any]] = json.loads(path.read_text())["features"]
    return features


def truth(p: dict[str, Any]) -> str | None:
    """``cropland``, ``natural`` or ``None`` (mixed land), by the perimeter's CORINE shares."""
    if float(p["AGRIAREAS"] or 0) >= PURE:
        return "cropland"
    if sum(float(p[k] or 0) for k in NATURAL_CORINE) >= PURE:
        return "natural"
    return None


async def cases(first: int, last: int, folder: Path) -> list[dict[str, Any]]:
    """The perimeters of ``first..last`` with a land truth, and the detections inside each."""
    async with httpx.AsyncClient(timeout=600) as client:
        features = await perimeters(client, folder)
        index: dict[tuple[int, int], list[Hotspot]] = defaultdict(list)
        for year in range(first, last + 1):
            rows = await fetch_archive(client, VIIRS_SNPP, year, "Italy", retry=RetryPolicy())
            for h in select_fires(rows or []):
                index[int(h.latitude * 10), int(h.longitude * 10)].append(h)
    found = []
    for f in features:
        p, geometry = f["properties"], f.get("geometry") or {}
        year = int(p["FIREDATE"][:4])
        kind = truth(p)
        if p.get("COUNTRY") != "IT" or not first <= year <= last or kind is None:
            continue
        if geometry.get("type") not in ("Polygon", "MultiPolygon"):
            continue
        start = date.fromisoformat(p["FIREDATE"][:10]) - timedelta(days=1)
        end = date.fromisoformat((p.get("FINALDATE") or p["FIREDATE"])[:10]) + timedelta(days=1)
        polygons = (
            [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
        )
        xs = [pt[0] for rings in polygons for ring in rings for pt in ring]
        ys = [pt[1] for rings in polygons for ring in rings for pt in ring]
        near = (
            h
            for i in range(int(min(ys) * 10), int(max(ys) * 10) + 1)
            for j in range(int(min(xs) * 10), int(max(xs) * 10) + 1)
            for h in index[i, j]
        )
        rows = [
            h
            for h in near
            if start <= h.acq_date <= end and inside(h.longitude, h.latitude, geometry)
        ]
        rows.sort(key=lambda h: (h.acq_date, h.acq_time))
        found.append({"id": p["id"], "year": year, "truth": kind, "rows": rows})
    return found


def land_cover(found: list[dict[str, Any]], folder: Path) -> dict[str, dict[int, float]]:
    """WorldCover class shares under each seen perimeter's event, cached in ``folder``."""
    path = folder / "burning-validation_land_Italy.json"
    cache: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {}
    todo = [c for c in found if c["rows"] and c["id"] not in cache]
    local = threading.local()

    def read(case: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if not hasattr(local, "land"):
            local.land = WorldCover.synced()
        shares, sampled = event_land_cover(FireEvent.of(case["rows"]), local.land)
        return case["id"], {"shares": {str(k): v for k, v in shares.items()}, "sampled": sampled}

    with ThreadPoolExecutor(8) as pool:  # each thread its own WorldCover
        for n, (key, value) in enumerate(pool.map(read, todo), 1):
            cache[key] = value
            if n % 500 == 0:
                print(f"  land cover read for {n:,} of {len(todo):,} perimeters", flush=True)
                path.write_text(json.dumps(cache))
    path.write_text(json.dumps(cache))
    return {key: {int(k): v for k, v in value["shares"].items()} for key, value in cache.items()}


def regroup(shares: dict[int, float], grassland: str) -> dict[int, float]:
    """WorldCover shares with grassland counted as natural (as is), as crop, or as neither."""
    if grassland == "natural" or GRASSLAND not in shares:
        return shares
    out = {k: v for k, v in shares.items() if k != GRASSLAND}
    to = CROPLAND if grassland == "crop" else NOWHERE
    out[to] = out.get(to, 0.0) + shares[GRASSLAND]
    return out


def predicted(shares: dict[int, float], rules: BurningRules, grassland: str) -> str | None:
    """``natural`` (wildfire), ``cropland`` (either crop kind), or ``None`` (no answer)."""
    if not shares:
        return None  # unknown
    kind = land_kind(regroup(shares, grassland), rules)[0]
    return kind if kind in ("natural", "cropland") else None


def score(
    found: Iterable[dict[str, Any]],
    land: dict[str, dict[int, float]],
    rules: BurningRules,
    grassland: str = "natural",
) -> dict[str, dict[str, float]]:
    """Precision, recall and F1 per truth, with the counts behind them."""
    right: Counter[str] = Counter()
    said: Counter[str] = Counter()
    true: Counter[str] = Counter()
    for c in found:
        true[c["truth"]] += 1
        p = predicted(land[c["id"]], rules, grassland)
        if p is not None:
            said[p] += 1
            right[p] += p == c["truth"]
    out = {}
    for kind in ("natural", "cropland"):
        precision = right[kind] / said[kind] if said[kind] else 0.0
        recall = right[kind] / true[kind] if true[kind] else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        out[kind] = {"precision": precision, "recall": recall, "f1": f1, "right": right[kind],
                     "said": said[kind], "true": true[kind]}  # fmt: skip
    return out


def macro(s: dict[str, dict[str, float]]) -> float:
    return (s["natural"]["f1"] + s["cropland"]["f1"]) / 2


def distance(rules: BurningRules, grassland: str) -> float:
    """How far a candidate is from the rules of 0.12.0, for ties."""
    return (
        abs(rules.natural_share - RULES_0_12.natural_share)
        + abs(rules.crop_share - RULES_0_12.crop_share)
        + abs(rules.crop_natural_max - RULES_0_12.crop_natural_max)
        + (grassland != "natural")
    )


def line(name: str, s: dict[str, dict[str, float]]) -> str:
    parts = [
        f"{label} P {100 * s[k]['precision']:.1f}% ({s[k]['right']}/{s[k]['said']}) "
        f"R {100 * s[k]['recall']:.1f}% ({s[k]['right']}/{s[k]['true']})"
        for k, label in (("natural", "wildfire"), ("cropland", "crop"))
    ]
    return f"  {name:28s} mean F1 {macro(s):.3f} | " + " | ".join(parts)


def describe(rules: BurningRules, grassland: str) -> str:
    return (
        f"natural_share={rules.natural_share}, crop_share={rules.crop_share}, "
        f"crop_natural_max={rules.crop_natural_max}, grassland as {grassland}"
    )


def main() -> None:
    folder = default_directory()
    found = asyncio.run(cases(FIT[0], TEST[1], folder))
    seen = [c for c in found if c["rows"]]
    land = land_cover(seen, folder)
    fit = [c for c in seen if FIT[0] <= c["year"] <= FIT[1]]
    test = [c for c in seen if TEST[0] <= c["year"] <= TEST[1]]
    for name, part in (("fit", fit), ("test", test)):
        span = FIT if name == "fit" else TEST
        every = [c for c in found if span[0] <= c["year"] <= span[1]]
        counts = Counter(c["truth"] for c in part)
        print(
            f"{name} {span[0]}-{span[1]}: {len(every):,} pure perimeters, {len(part):,} seen "
            f"by VIIRS ({counts['natural']:,} natural, {counts['cropland']:,} cropland)"
        )

    print("\nWorldCover under the seen perimeters (mean share):")
    for kind in ("natural", "cropland"):
        group = [land[c["id"]] for c in seen if c["truth"] == kind and land[c["id"]]]
        mean = {
            name: sum(s.get(cls, 0.0) for s in group) / len(group)
            for cls, name in ((10, "tree"), (20, "shrub"), (30, "grass"), (40, "crop"))
        }
        print(f"  {kind:9s} " + ", ".join(f"{k} {100 * v:.0f}%" for k, v in mean.items()))

    grid = []
    for ns, cs, cnm, grass in itertools.product(*GRID.values()):
        rules = BurningRules(natural_share=ns, crop_share=cs, crop_natural_max=cnm)
        grid.append((rules, grass, score(fit, land, rules, grass)))
    best = min(grid, key=lambda g: (-round(macro(g[2]), 6), distance(g[0], g[1])))
    kept = [g for g in grid if g[2]["natural"]["recall"] >= MIN_WILDFIRE_RECALL]
    safe = min(kept, key=lambda g: (-round(macro(g[2]), 6), distance(g[0], g[1])))

    picks = {"rules of 0.12.0": (RULES_0_12, "natural"), "best on fit": best[:2]}
    picks["best, wildfire recall >= 95%"] = safe[:2]
    picks["defaults now"] = (BurningRules(), "natural")
    for name, (rules, grass) in picks.items():
        print(f"\n{name}: {describe(rules, grass)}")
        print(line(f"fit {FIT[0]}-{FIT[1]}", score(fit, land, rules, grass)))
        print(line(f"test {TEST[0]}-{TEST[1]}", score(test, land, rules, grass)))

    with CASES.open("rb") as f:
        bench = [c for c in tomllib.load(f)["case"] if "effis_id" in c]
    by_id = {c["id"]: c for c in found}
    print("\nthe benchmark's EFFIS cases (2021-2025, never fitted on):")
    for name, (rules, grass) in picks.items():
        right = 0
        for case in bench:
            c = by_id[case["effis_id"]]
            p = predicted(land[c["id"]], rules, grass) if c["rows"] else None
            right += p == c["truth"]
        print(f"  {name:28s} {right} of {len(bench)} right (no detection: a miss)")


if __name__ == "__main__":
    main()
