"""Build a national training set and report its size and class balance.

    uv run python docs/training_set_italy.py [COUNTRY] [FIRST-LAST] [SIZE_KM] [OUT]

Defaults: Italy, 2012-2025, 10 km cells of ETRS89-LAEA, and
``training-set_viirs-snpp_Italy_2012-2025_10km.csv.gz`` in the data
directory ($DATA_ROOT/firms-client). The archives and the static mask are
read from there, fetched once if missing (no key); the missing-data table
of FIRMS is read from the service (no key).

The cells are the archive's footprint (:func:`~firms_client.footprint`):
the 10 km cells holding at least one detection, of any type but offshore,
in the period. FIRMS cuts each archive at the border, so this draws the
country; a cell of it with no detection in all those years is left out.
"""

import asyncio
import gzip
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path

import httpx

from firms_client import (
    VIIRS_SNPP,
    LaeaGrid,
    RetryPolicy,
    build_training_set,
    default_directory,
    fetch_archive,
    fetch_static_mask,
    footprint,
    missing_days,
    select,
    write_training_csv,
)

COUNTRY = sys.argv[1] if len(sys.argv) > 1 else "Italy"
FIRST, _, LAST = (sys.argv[2] if len(sys.argv) > 2 else "2012-2025").partition("-")
FIRST_YEAR, LAST_YEAR = int(FIRST), int(LAST or FIRST)
SIZE_KM = float(sys.argv[3]) if len(sys.argv) > 3 else 10.0
NAME = f"training-set_viirs-snpp_{COUNTRY}_{FIRST_YEAR}-{LAST_YEAR}_{SIZE_KM:g}km.csv.gz"
OUT = Path(sys.argv[4]) if len(sys.argv) > 4 else default_directory() / NAME


async def load() -> tuple[list, object, object]:
    rows = []
    retry = RetryPolicy()
    async with httpx.AsyncClient(timeout=300) as client:
        for year in range(FIRST_YEAR, LAST_YEAR + 1):
            found = await fetch_archive(client, VIIRS_SNPP, year, COUNTRY, retry=retry)
            if found is None:
                raise SystemExit(f"no {VIIRS_SNPP.slug} archive for {COUNTRY} in {year}")
            rows += found
        mask = await fetch_static_mask(client, COUNTRY, retry=retry, today=date.today())
        missing = await missing_days(client, retry=retry)
    return rows, mask, missing


began = time.perf_counter()
rows, mask, missing = asyncio.run(load())
grid = LaeaGrid(size_m=SIZE_KM * 1000)
cells = footprint(rows, grid)
fires = select(rows, vegetation_only=False)
start, end = date(FIRST_YEAR, 1, 1), date(LAST_YEAR, 12, 31)
loaded = time.perf_counter()

per_year: Counter[int] = Counter()
unobserved_days: set[date] = set()


def tally(table):  # the balance per year, on the way to the file
    for row in table:
        if row["fire"] == 1:
            per_year[row["date"].year] += 1
        elif row["fire"] is None:
            unobserved_days.add(row["date"])
        yield row


OUT.parent.mkdir(parents=True, exist_ok=True)
with gzip.open(OUT, "wt", encoding="utf-8", newline="") as out:
    table = build_training_set(
        fires, grid=grid, start=start, end=end, cells=cells, mask=mask, missing=missing
    )
    balance = write_training_csv(tally(table), out)
built = time.perf_counter()

observed = balance.fire + balance.no_fire
print(f"{COUNTRY}, VIIRS S-NPP, {start} to {end}, {SIZE_KM:g} km cells (ETRS89-LAEA)")
print(f"detections in the archives: {len(rows):,}; after select(): {len(fires):,}")
print(f"cells (archive footprint): {len(cells):,}; days: {(end - start).days + 1:,}")
print(balance.describe())
print(f"fire share of the observed cell-days: {100 * balance.fire / observed:.3f}%")
print(f"days not observed (no S-NPP data, or before its first day): {len(unobserved_days)}")
print("fire cell-days per year: " + ", ".join(f"{y} {n:,}" for y, n in sorted(per_year.items())))
print(f"file: {OUT} ({OUT.stat().st_size / 1e6:.1f} MB gzip)")
print(f"time: {loaded - began:.0f} s to load, {built - loaded:.0f} s to build and write")
