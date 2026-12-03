"""Measure the static-source mask: learn on past years, predict a year it never saw.

    uv run python docs/evaluate_mask.py [COUNTRY] [TEST_YEAR] [DATA_DIR]

The mask is built from the country's VIIRS S-NPP archives from 2012 to the
year before TEST_YEAR. The TEST_YEAR archive is then stripped of its
``type`` column, as near-real-time rows are, labelled by the mask, and
compared with what FIRMS really said. Archives are fetched once into
DATA_DIR (default: the firms-client data directory, ``$DATA_ROOT/firms-client``).

Rows near an active volcano are labelled by a rule that is not learnt
(``firms_client.volcanoes``): FIRMS types part of a lava flow ``0``, so
there the truth itself is in doubt. They are counted, and shown apart.

It also prints what the mask costs (the time ``build_static_mask`` takes on
the rows already read, and the size of the JSON ``StaticMask.save`` writes)
and, for the type-0 detections it masks, which rule masked them: a
``labelled`` cell, a ``persistent`` cell, the ``volcanic`` rule, or a
static neighbour.
"""

import asyncio
import sys
import tempfile
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

import httpx
from limen_common.http import RetryPolicy

from firms_client import (
    VIIRS_SNPP,
    Hotspot,
    build_static_mask,
    cluster,
    fetch_archive,
    select,
)

COUNTRY = sys.argv[1] if len(sys.argv) > 1 else "Italy"
TEST = int(sys.argv[2]) if len(sys.argv) > 2 else 2025
DATA = Path(sys.argv[3]) if len(sys.argv) > 3 else None


async def load() -> tuple[list, list]:
    train = []
    async with httpx.AsyncClient(timeout=300) as client:
        for year in range(VIIRS_SNPP.first_year, TEST):
            rows = await fetch_archive(client, VIIRS_SNPP, year, COUNTRY, DATA, retry=RetryPolicy())
            train += rows or []
        test = await fetch_archive(client, VIIRS_SNPP, TEST, COUNTRY, DATA, retry=RetryPolicy())
    assert test is not None
    return train, test


def pct(a: int, b: int) -> str:
    return f"{100 * a / b:.1f}%" if b else "-"


started = time.perf_counter()
train, test = asyncio.run(load())
loaded = time.perf_counter() - started
started = time.perf_counter()
mask = build_static_mask(train)
built = time.perf_counter() - started
with tempfile.TemporaryDirectory() as tmp:
    size_mb = mask.save(Path(tmp) / "mask.json").stat().st_size / 1e6
reasons = Counter(v.reason for v in mask.cells.values())
print(f"{COUNTRY}: trained on {len(train):,} detections {VIIRS_SNPP.first_year}-{TEST - 1}")
print(f"static cells: {len(mask.cells):,} ({dict(reasons)}), known cells: {len(mask.known):,}")
print(f"read the archives in {loaded:.0f} s, built the mask in {built:.1f} s, {size_mb:.1f} MB")

truth = [h.detection_type for h in test]
stripped = [replace(h, detection_type=None) for h in test]
labelled = mask.label(stripped)
predicted = [h.detection_type for h in labelled]

static_true = sum(1 for t in truth if t in (1, 2, 3))
veg_true = sum(1 for t in truth if t == 0)
caught = sum(1 for t, p in zip(truth, predicted, strict=True) if t in (1, 2, 3) and p is not None)
masked_veg = sum(1 for t, p in zip(truth, predicted, strict=True) if t == 0 and p is not None)
flagged = sum(1 for p in predicted if p is not None)
same = sum(1 for t, p in zip(truth, predicted, strict=True) if t in (1, 2, 3) and p == t)

print(f"\n{TEST}, type hidden: {len(test):,} detections, {static_true:,} really static (type 1-3)")
print(f"  static caught (recall):      {caught:,} / {static_true:,} = {pct(caught, static_true)}")
print(f"  right static type:           {same:,} / {caught:,} = {pct(same, caught)}")
print(f"  precision:                   {caught:,} / {flagged:,} = {pct(caught, flagged)}")
print(f"  type 0 masked:               {masked_veg:,} / {veg_true:,} = {pct(masked_veg, veg_true)}")


def masked_by(h: Hotspot) -> str:
    """Which rule masked a detection: its own cell's reason, or a neighbour."""
    found = mask.verdict(h)
    if found is not None and found.reason == "volcanic":
        return "volcanic"
    own = mask.cells.get(mask.cell_of(h.latitude, h.longitude))
    return own.reason if own is not None else "neighbour"


by_reason = Counter(
    masked_by(h)
    for h, t, p in zip(stripped, truth, predicted, strict=True)
    if t == 0 and p is not None
)
print(f"  type 0 masked, by rule:      {dict(by_reason.most_common())}")
# A cell where FIRMS itself types other detections 1-3 is a known site: its
# type-0 detections are FIRMS's own inconsistency more than a missed fire.
sites = {
    mask.cell_of(h.latitude, h.longitude) for h in train + test if h.detection_type in (1, 2, 3)
}
at_sites = sum(
    1
    for h, t, p in zip(stripped, truth, predicted, strict=True)
    if t == 0 and p is not None and mask.cell_of(h.latitude, h.longitude) in sites
)
print(f"  of them where FIRMS types other detections 1-3: {pct(at_sites, masked_veg)}")
# The volcanic rule is not learnt: rows within MaskRules.volcano_km of an active volcano.
rule = [(v := mask.verdict(h)) is not None and v.reason == "volcanic" for h in stripped]
by_rule = Counter(t for t, r in zip(truth, rule, strict=True) if r)
learnt_caught = caught - sum(n for t, n in by_rule.items() if t in (1, 2, 3))
learnt_flagged = flagged - sum(by_rule.values())
print(f"  by the volcanic rule:        {sum(by_rule.values()):,} rows, FIRMS types {dict(by_rule)}")
print(
    f"  precision, learnt cells:     {learnt_caught:,} / {learnt_flagged:,} = "
    f"{pct(learnt_caught, learnt_flagged)}"
)

real = select(test)
without = select(stripped)
with_mask = select(labelled)
index = {id(h): t for h, t in zip(stripped, truth, strict=True)}
index.update({id(h): t for h, t in zip(labelled, truth, strict=True)})
print("\nselect(), as an alert would see it:")
print(f"  with FIRMS type (truth):     {len(real):,} fires")
no_mask_static = sum(1 for h in without if index[id(h)] in (1, 2, 3))
mask_static = sum(1 for h in with_mask if index[id(h)] in (1, 2, 3))
print(f"  NRT-like, no type:           {len(without):,} fires, {no_mask_static:,} of them static")
print(f"  NRT-like + mask:             {len(with_mask):,} fires, {mask_static:,} of them static")
print(f"  static sources removed:      {pct(no_mask_static - mask_static, no_mask_static)}")

events = cluster([h for h in with_mask if index[id(h)] in (1, 2, 3)])
print(f"\nstatic detections still kept form {len(events):,} events; the largest:")
for e in events[:5]:
    kinds = Counter(index[id(h)] for h in e.hotspots)
    where = f"{e.latitude:.3f}, {e.longitude:.3f}"
    print(f"  {where}  {e.size:>3} hotspots  {e.start}..{e.end}  types {dict(kinds)}")
