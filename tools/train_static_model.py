"""Train ``src/firms_client/data/static_model.json`` and measure it against the mask.

The model of :mod:`firms_client.static_model`: gradient-boosted trees
(scikit-learn ``HistGradientBoostingClassifier``) on the VIIRS S-NPP
archives, FIRMS ``type`` 2 and 3 (static land sources, offshore) against
``type`` 0 (vegetation). ``type`` 1 (volcanoes) is left out of the labels:
a short, known list that the mask and the volcano catalogue handle, and
in Italy it would teach the model that Etna's lava is what a static source
looks like. Volcano rows still count in the history (fire-days, mask).

* train: Italy and Spain, target years 2013-2022, each seen with 0, 1, 2,
  3, 5 years of history before it and with all of it (the history gives
  the fire-days and the mask of ``static_km``);
* threshold: the one with the best F1 on Italy and Spain 2023;
* test: Greece and Portugal, 2024 and 2025, countries and years never
  seen, with N = 0, 1, 2, 3, 5, 8 and all years of history; the mask built
  from the same N years is the baseline.

Writes the model, its card (``data/static_model.md``) and the measures
(``tools/static_model_results.json``). Archives are fetched once into the
data directory (no key):

    uv run --group ml python tools/train_static_model.py
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier

from firms_client import VIIRS_SNPP, Hotspot, RetryPolicy, build_static_mask, fetch_archive
from firms_client.static_model import StaticModel, stack, static_features

ROOT = Path(__file__).parents[1]
MODEL = ROOT / "src" / "firms_client" / "data" / "static_model.json"
CARD = ROOT / "src" / "firms_client" / "data" / "static_model.md"
RESULTS = ROOT / "tools" / "static_model_results.json"

TRAIN = ("Italy", "Spain")
TEST = ("Greece", "Portugal")
FIRST = VIIRS_SNPP.first_year
TRAIN_YEARS = range(2013, 2023)
VALIDATION_YEAR = 2023
TEST_YEARS = (2024, 2025)
TRAIN_HISTORY: tuple[int | None, ...] = (0, 1, 2, 3, 5, None)  # None: every year before
TEST_HISTORY: tuple[int | None, ...] = (0, 1, 2, 3, 5, 8, None)
PARAMS: dict[str, Any] = {
    "max_iter": 120,
    "learning_rate": 0.1,
    "max_leaf_nodes": 15,
    "min_samples_leaf": 100,
    "l2_regularization": 1.0,
    "early_stopping": False,
    "random_state": 0,
}

Archive = dict[int, list[Hotspot]]


async def load(countries: tuple[str, ...]) -> dict[str, Archive]:
    out: dict[str, Archive] = {}
    async with httpx.AsyncClient(timeout=300, follow_redirects=True) as client:
        for country in countries:
            out[country] = {}
            for year in range(FIRST, max(TEST_YEARS) + 1):
                rows = await fetch_archive(client, VIIRS_SNPP, year, country, retry=RetryPolicy())
                if rows is not None:
                    out[country][year] = rows
    return out


def history_of(archive: Archive, year: int, n: int | None) -> list[Hotspot]:
    first = FIRST if n is None else year - n
    return [h for y in range(max(first, FIRST), year) for h in archive.get(y, [])]


def examples(
    archive: Archive, year: int, n: int | None
) -> tuple[list[Hotspot], list[list[float]], np.ndarray, list[bool]]:
    """The labelled rows of ``year`` (type 0, 2, 3), features, labels, mask verdicts."""
    history = history_of(archive, year, n)
    mask = build_static_mask(history) if history else None
    rows = [h for h in archive[year] if h.detection_type in (0, 2, 3)]
    found = static_features(rows, history=history, mask=mask)
    feats = stack([f for f in found if f is not None])
    labels = np.array([h.detection_type in (2, 3) for h in rows], dtype=bool)
    masked = [mask is not None and mask.verdict(h) is not None for h in rows]
    return rows, feats, labels, masked


def export(model: HistGradientBoostingClassifier) -> tuple[float, list[list[list[float]]]]:
    """The trees of a fitted binary model as the node lists of ``StaticModel``."""
    trees = []
    for (predictor,) in model._predictors:
        nodes = predictor.nodes
        tree = []
        for node in nodes:
            if node["is_leaf"]:
                tree.append([round(float(node["value"]), 7)])
            else:
                tree.append(
                    [
                        int(node["feature_idx"]),
                        min(float(node["num_threshold"]), 1e300),  # no Infinity in JSON
                        int(node["missing_go_to_left"]),
                        int(node["left"]),
                        int(node["right"]),
                    ]
                )
        trees.append(tree)
    return float(model._baseline_prediction.ravel()[0]), trees


def scores(truth: np.ndarray, flagged: np.ndarray) -> dict[str, Any]:
    """Per-class precision and recall: static (type 2-3) and vegetation (type 0)."""
    tp = int((truth & flagged).sum())
    fp = int((~truth & flagged).sum())
    fn = int((truth & ~flagged).sum())
    tn = int((~truth & ~flagged).sum())

    def ratio(a: int, b: int) -> float | None:
        return round(a / b, 4) if b else None

    precision, recall = ratio(tp, tp + fp), ratio(tp, tp + fn)
    f1 = round(2 * precision * recall / (precision + recall), 4) if precision and recall else None
    return {
        "static": {"precision": precision, "recall": recall, "f1": f1, "n": tp + fn},
        "vegetation": {"precision": ratio(tn, tn + fn), "recall": ratio(tn, tn + fp), "n": tn + fp},
        "counts": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
    }


def best_threshold(truth: np.ndarray, p: np.ndarray) -> float:
    best, cut = -1.0, 0.5
    for t in np.arange(0.05, 0.96, 0.01):
        f1 = scores(truth, p >= t)["static"]["f1"] or 0.0
        if f1 > best:
            best, cut = f1, round(float(t), 2)
    return cut


def main() -> None:
    began = time.monotonic()
    data = asyncio.run(load(TRAIN + TEST))
    x: list[list[float]] = []
    y: list[np.ndarray] = []
    for country in TRAIN:
        for year in TRAIN_YEARS:
            for n in TRAIN_HISTORY:
                if n is not None and year - n < FIRST:
                    continue
                _, feats, labels, _ = examples(data[country], year, n)
                x += feats
                y.append(labels)
        print(f"{country}: features done ({time.monotonic() - began:.0f} s)", flush=True)
    xa, ya = np.array(x), np.concatenate(y)
    print(f"training rows: {len(ya):,}, static {int(ya.sum()):,}", flush=True)
    model = HistGradientBoostingClassifier(**PARAMS).fit(xa, ya)

    vx: list[list[float]] = []
    vy: list[np.ndarray] = []
    for country in TRAIN:
        for n in TRAIN_HISTORY:
            _, feats, labels, _ = examples(data[country], VALIDATION_YEAR, n)
            vx += feats
            vy.append(labels)
    vxa, vya = np.array(vx), np.concatenate(vy)
    cut = best_threshold(vya, model.predict_proba(vxa)[:, 1])
    print(f"threshold (best F1 on {TRAIN} {VALIDATION_YEAR}): {cut}", flush=True)

    baseline, trees = export(model)
    shipped = StaticModel(
        baseline=baseline,
        trees=tuple(tuple(tuple(node) for node in tree) for tree in trees),
        threshold=cut,
        meta={
            "trained_on": list(TRAIN),
            "years": [TRAIN_YEARS.start, TRAIN_YEARS.stop - 1],
            "validation_year": VALIDATION_YEAR,
            "history_years": ["all" if n is None else n for n in TRAIN_HISTORY],
            "product": VIIRS_SNPP.slug,
            "labels": "type 2 and 3 = 1, type 0 = 0; type 1 left out",
            "rows": len(ya),
            "params": {k: v for k, v in PARAMS.items() if k != "random_state"},
        },
    )
    shipped.save(MODEL)

    # The exported trees must give sklearn's probabilities.
    sample = vxa[:: max(1, len(vxa) // 5000)]
    ours = np.array([shipped.probability(_row(r)) for r in sample], dtype=float)
    parity = float(np.abs(ours - model.predict_proba(sample)[:, 1]).max())
    print(f"parity with sklearn on {len(sample):,} rows: max |dp| = {parity:.2e}", flush=True)
    assert parity < 1e-4, parity

    results: dict[str, Any] = {"threshold": cut, "parity_max_abs": parity, "test": []}
    for country in TEST:
        for year in TEST_YEARS:
            for n in TEST_HISTORY:
                rows, feats, labels, masked = examples(data[country], year, n)
                p = np.array([shipped.probability(_row(r)) for r in feats], dtype=float)
                by_model = p >= cut
                by_mask = np.array(masked, dtype=bool)
                years = year - FIRST if n is None else min(n, year - FIRST)
                entry = {
                    "country": country,
                    "year": year,
                    "history_years": years,
                    "rows": len(rows),
                    "mask": scores(labels, by_mask),
                    "model": scores(labels, by_model),
                    "mask_or_model": scores(labels, by_mask | by_model),
                    "model_at_0.5": scores(labels, p >= 0.5),
                }
                # Where the mask has nothing to say: the static rows it misses.
                rest = ~by_mask
                entry["outside_mask"] = scores(labels[rest], by_model[rest])
                results["test"].append(entry)
                m, o = entry["mask"]["static"], entry["model"]["static"]
                print(
                    f"{country} {year} N={years:>2}: mask P {m['precision']} R {m['recall']}"
                    f" | model P {o['precision']} R {o['recall']}",
                    flush=True,
                )
    RESULTS.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")
    CARD.write_text(card(shipped, results), encoding="utf-8")
    print(f"done in {time.monotonic() - began:.0f} s; {MODEL.stat().st_size:,} bytes")


def _row(values: Any) -> Any:
    from firms_client.static_model import StaticFeatures

    clean = [None if isinstance(v, float) and math.isnan(v) else float(v) for v in values]
    return StaticFeatures(*clean)


def pooled(results: dict[str, Any], method: str, history: int | str) -> dict[str, Any]:
    """Greece and Portugal, 2024 and 2025 together, at one history length."""
    keys = ("tp", "fp", "fn", "tn")
    total = dict.fromkeys(keys, 0)
    for e in results["test"]:
        full = e["history_years"] == e["year"] - FIRST
        if e["history_years"] == history or (history == "all" and full):
            for k in keys:
                total[k] += e[method]["counts"][k]
    truth = np.array([True] * (total["tp"] + total["fn"]) + [False] * (total["fp"] + total["tn"]))
    flagged = np.array(
        [True] * total["tp"] + [False] * total["fn"] + [True] * total["fp"] + [False] * total["tn"]
    )
    return scores(truth, flagged)


def card(model: StaticModel, results: dict[str, Any]) -> str:
    def pct(v: float | None) -> str:
        return "-" if v is None else f"{100 * v:.1f}%"

    lines = [
        "# Static-source model card",
        "",
        "`static_model.json`: the probability that a VIIRS detection is a static",
        "source (industry, gas flare, offshore platform) rather than a vegetation",
        "fire. Read by `firms_client.static_model`, in pure Python. Built by",
        "`tools/train_static_model.py`; every number below comes from it.",
        "",
        "## Data",
        "",
        "- Product: VIIRS S-NPP 375 m, FIRMS yearly country archives (standard",
        "  processing, with the `type` column). Open, no key.",
        f"- Training: {', '.join(TRAIN)}, target years {TRAIN_YEARS.start}-"
        f"{TRAIN_YEARS.stop - 1}, each with 0, 1, 2, 3, 5 and all earlier years",
        f"  (from {FIRST}) as history: {model.meta['rows']:,} rows.",
        f"- Threshold: {model.threshold}, the best static F1 on {', '.join(TRAIN)}"
        f" {VALIDATION_YEAR}",
        "  (a year the trees did not see).",
        f"- Test: {', '.join(TEST)}, {', '.join(map(str, TEST_YEARS))}: countries and"
        " years never seen.",
        "- Labels: FIRMS `type` 2 (static land source) and 3 (offshore) are 1,",
        "  `type` 0 (presumed vegetation) is 0. `type` 1 (active volcano) is left",
        "  out of training and test: a short known list, and Etna's lava would",
        "  teach the model a fire-like static source. Volcano rows still count in",
        "  the history. The model outputs one static class: `label()` writes `type` 2.",
        "",
        "## Features",
        "",
        "`frp_mw`, `brightness_k` (I4), `bt_diff_k` (I4 - I5), `day` (1/0), `scan_km`,",
        "`track_km`, `fire_days_cell` and `fire_days_near` (distinct days with a",
        "detection in the 0.01° cell, and in it with its 8 neighbours, before the",
        "row's day: from the history and the earlier days of the rows scored),",
        "`static_km` (distance to the nearest cell of the static mask built from",
        "the same history; missing with no history). No position: the model must",
        "not learn where Italian steelworks are.",
        "",
        "## Model",
        "",
        "scikit-learn `HistGradientBoostingClassifier`, "
        + ", ".join(f"`{k}={v}`" for k, v in model.meta["params"].items())
        + f": {len(model.trees)} trees, exported to JSON (max difference from",
        f"scikit-learn's probability on a validation sample: {results['parity_max_abs']:.1e}).",
        "",
        "## Metrics: Greece and Portugal, 2024 and 2025 pooled",
        "",
        "N is the years of archive before the test year given to both the mask",
        "(built from them) and the model (fire-days, `static_km`). `all` is 2012",
        "to the year before. Static = FIRMS type 2-3, vegetation = type 0.",
        "",
        "| N | method | static precision | static recall | vegetation precision |"
        " vegetation recall |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for n in [*[h for h in TEST_HISTORY if h is not None], "all"]:
        for method in ("mask", "model", "mask_or_model"):
            s = pooled(results, method, n)
            lines.append(
                f"| {n} | {method.replace('_', ' ')} | {pct(s['static']['precision'])} |"
                f" {pct(s['static']['recall'])} | {pct(s['vegetation']['precision'])} |"
                f" {pct(s['vegetation']['recall'])} |"
            )
    lines += ["", "Static F1, mask against model:", ""]
    for n in [*[h for h in TEST_HISTORY if h is not None], "all"]:
        f_mask = pooled(results, "mask", n)["static"]["f1"]
        f_model = pooled(results, "model", n)["static"]["f1"]
        lines.append(f"- N = {n}: {f_mask or 0:.3f} against {f_model or 0:.3f}")
    lines += [
        "",
        "Per country and year: `tools/static_model_results.json`.",
        "",
        "## Limits",
        "",
        "- VIIRS S-NPP only; NOAA-20/21 rows are scored the same way (same",
        "  instrument) but were not in training; MODIS rows get no probability.",
        "- Trained on two Mediterranean countries; tested on two more.",
        "- The fire-days use the earlier days of the rows scored: a live system",
        "  must pass the rows of the days before as `history`. The mask is built",
        "  from archive years only: at N = 0 it has nothing, the model has the",
        "  current year's fire-days and the pixel.",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
