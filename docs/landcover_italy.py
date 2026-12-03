"""What burns in a country's fire events, by ESA WorldCover land cover.

    uv run python docs/landcover_italy.py [COUNTRY] [YEAR] [SAMPLE] [DATA_DIR] [bucket]

Clusters the year's VIIRS fires into events, then classifies the largest
100 and a random SAMPLE of the rest (default 300) as wildfire, crop
burning, cropland fire, other or mixed, and prints the split by kind and
by month. This is a description of what the map says under the pixels;
the validation against the EFFIS burnt areas is ``docs/validate_burning.py``.

Last, what the ``other`` events of the sample are: how many hotspots, by
day or by night, how strong (FRP), built-up or bare ground, and whether
the static-source mask of the years before (``fetch_static_mask``, up to
YEAR - 1) knows the place.

WorldCover is read from the tiles in the data directory when there are
some (``download_worldcover`` or ``firms init Italy --bbox 6,35,19,48``
first: 23 tiles, 1.3 GB), else from ESA's bucket; ``bucket`` forces the
bucket.
"""

import asyncio
import random
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import httpx

from firms_client import (
    VIIRS_SNPP,
    StaticMask,
    WorldCover,
    classify_burning,
    cluster,
    fetch_archive,
    fetch_static_mask,
    select,
)
from firms_client.landcover import WORLDCOVER_URL

COUNTRY = sys.argv[1] if len(sys.argv) > 1 else "Italy"
YEAR = int(sys.argv[2]) if len(sys.argv) > 2 else 2025
SAMPLE = int(sys.argv[3]) if len(sys.argv) > 3 else 300
DATA = Path(sys.argv[4]) if len(sys.argv) > 4 and sys.argv[4] else None
BUCKET = len(sys.argv) > 5 and sys.argv[5] == "bucket"


async def load() -> tuple[list, StaticMask]:
    async with httpx.AsyncClient(timeout=300) as client:
        rows = await fetch_archive(client, VIIRS_SNPP, YEAR, COUNTRY, DATA)
        mask = await fetch_static_mask(client, COUNTRY, last_year=YEAR - 1, directory=DATA)
    assert rows is not None
    return rows, mask


rows, mask = asyncio.run(load())
events = cluster(select(rows))
largest, rest = events[:100], events[100:]
random.seed(YEAR)
sampled = random.sample(rest, min(SAMPLE, len(rest)))
sampled.sort(key=lambda e: (round(e.latitude, 1), round(e.longitude, 1)))  # reuse blocks
print(
    f"{COUNTRY} {YEAR}: {len(events):,} events; "
    f"classifying the largest 100 and {len(sampled):,} others"
)

start = time.time()
results = {"largest": Counter(), "sample": Counter()}
by_month: dict[str, Counter] = defaultdict(Counter)
frp: dict[str, float] = defaultdict(float)
examples: dict[str, list] = defaultdict(list)
others: list = []
land_cover = WorldCover(WORLDCOVER_URL) if BUCKET else WorldCover.synced(DATA)
print(f"WorldCover from {land_cover.source}")
with land_cover as land:
    for group, chosen in (("largest", largest), ("sample", sampled)):
        for event in chosen:
            verdict = classify_burning(event, land)
            results[group][verdict.kind] += 1
            if group == "sample":
                by_month[verdict.kind][event.start.month] += 1
                if verdict.kind == "other":
                    others.append((event, verdict))
            frp[verdict.kind] += event.total_frp_mw
            if len(examples[verdict.kind]) < 3 and group == "largest":
                examples[verdict.kind].append((event, verdict))
print(f"{time.time() - start:.0f} s")

for group, counts in results.items():
    n = sum(counts.values())
    split = ", ".join(f"{k} {100 * v / n:.0f}%" for k, v in counts.most_common())
    print(f"{group:8s} ({n}): {split}")

print("\nsample by month (events):")
kinds = [k for k, _ in results["sample"].most_common()]
print("      " + "".join(f"{k[:13]:>14s}" for k in kinds))
for m in range(1, 13):
    print(f"  {m:2d}  " + "".join(f"{by_month[k][m]:>14d}" for k in kinds))

print("\nlargest events, examples:")
for kind, items in examples.items():
    for event, verdict in items:
        print(
            f"  {kind:14s} {event.start} {event.latitude:.3f},{event.longitude:.3f} "
            f"{event.size:>4} hotspots {event.total_frp_mw:>7.0f} MW  {verdict.reason}"
        )

if others:
    n = len(others)
    single = sum(1 for e, _ in others if e.size == 1)
    day = sum(1 for e, _ in others if all(h.daynight == "D" for h in e.hotspots))
    median_frp = statistics.median(e.total_frp_mw for e, _ in others)
    built = sum(
        1 for _, v in others if v.shares.get("built_up", 0) >= v.shares.get("bare_sparse", 0)
    )
    known = sum(1 for e, _ in others if any(mask.verdict(h) for h in e.hotspots))
    print(f"\nthe {n} 'other' events of the sample:")
    print(f"  one hotspot: {single}; by day only: {day}; median FRP {median_frp:.1f} MW")
    print(f"  mostly built-up: {built}, mostly bare: {n - built}")
    print(f"  in or next to a static cell of {VIIRS_SNPP.first_year}-{YEAR - 1}: {known}")
    for event, verdict in sorted(others, key=lambda ev: -ev[0].total_frp_mw)[:10]:
        night = "night" if any(h.daynight == "N" for h in event.hotspots) else "day"
        static = "static cell" if any(mask.verdict(h) for h in event.hotspots) else ""
        print(
            f"  {event.start} {event.latitude:.3f},{event.longitude:.3f} {event.size} hotspots "
            f"{event.total_frp_mw:5.1f} MW {night:5s} {verdict.reason} {static}"
        )
