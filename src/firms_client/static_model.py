"""A learned probability that a detection is a static source, for places with little history.

The static-source mask (:mod:`firms_client.mask`) knows only the places the
archives saw: a new flare, biogas plant or factory, or a country with a few
years of archive, is missed until it has history. This module scores each
detection on its own, from what the satellite measured and from what is
known around it:

==================  ========================================================
``frp_mw``          fire radiative power
``brightness_k``    the 4 µm brightness (VIIRS I4)
``bt_diff_k``       the 4 µm minus the 11 µm brightness (I4 - I5)
``day``             1 by day, 0 by night
``scan_km``         the pixel size along scan
``track_km``        the pixel size along track
``fire_days_cell``  the distinct days with a detection in the row's 0.01°
                    cell, before the row's day
``fire_days_near``  the same over the cell and its 8 neighbours
``static_km``       the distance to the nearest static cell of a mask;
                    ``None`` with no mask (or an empty one)
==================  ========================================================

The fire-days count ``history`` (past rows, typed or not: the archives, or
the near-real-time rows of the days before) and the earlier days of the rows
being scored, never the row's own day: what a live system knows at the time.

The model is a gradient-boosted tree ensemble trained offline by
``tools/train_static_model.py`` (scikit-learn, not a dependency of this
package) on the VIIRS S-NPP archives of Italy and Spain, FIRMS ``type`` 2
and 3 against ``type`` 0. Its trees ship as JSON
(``data/static_model.json``) and are evaluated here in pure Python: no
extra is needed. The model card, with the data and the measured metrics on
Greece and Portugal, is ``data/static_model.md``.

:meth:`StaticModel.probability` is a probability, not a verdict; it is
``None`` for a MODIS row (out of the training domain). :meth:`StaticModel.label`
turns it into ``type`` 2 above a threshold, so that :func:`~firms_client.select`
drops the row, as :meth:`~firms_client.StaticMask.label` does.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING, Any

from firms_client.cells import _StaticIndex
from firms_client.hotspots import STATIC_LAND_SOURCE, Hotspot

if TYPE_CHECKING:
    from firms_client.mask import StaticMask

#: The features, in the order the model reads them.
STATIC_FEATURES: tuple[str, ...] = (
    "frp_mw",
    "brightness_k",
    "bt_diff_k",
    "day",
    "scan_km",
    "track_km",
    "fire_days_cell",
    "fire_days_near",
    "static_km",
)

_CELL_DEG = 0.01
_FORMAT = 1


@dataclass(frozen=True, slots=True)
class StaticFeatures:
    """What the model reads of one detection; ``None`` is not measured."""

    frp_mw: float | None
    brightness_k: float | None
    bt_diff_k: float | None
    day: float | None
    scan_km: float | None
    track_km: float | None
    fire_days_cell: float
    fire_days_near: float
    static_km: float | None

    def values(self) -> tuple[float | None, ...]:
        """The features in the order of :data:`STATIC_FEATURES`."""
        return tuple(getattr(self, name) for name in STATIC_FEATURES)


def static_features(
    hotspots: Iterable[Hotspot],
    *,
    history: Iterable[Hotspot] = (),
    mask: StaticMask | None = None,
) -> list[StaticFeatures | None]:
    """The features of each hotspot, in the order given; ``None`` for a MODIS row.

    ``history`` holds rows from before the ones scored (an archive, the
    live rows of the days before); ``mask`` gives ``static_km``.
    """
    rows = list(hotspots)
    days: dict[tuple[int, int], set[date]] = defaultdict(set)
    for h in history:
        days[_cell(h)].add(h.acq_date)
    index = _StaticIndex(mask) if mask is not None and mask.cells else None
    out: list[StaticFeatures | None] = [None] * len(rows)
    order = sorted(range(len(rows)), key=lambda i: rows[i].acq_date)
    start = 0
    while start < len(order):
        today = rows[order[start]].acq_date
        end = start
        while end < len(order) and rows[order[end]].acq_date == today:
            end += 1
        batch = order[start:end]
        counted: dict[tuple[int, int], tuple[int, int]] = {}
        nearest: dict[tuple[int, int], float | None] = {}
        for i in batch:
            h = rows[i]
            if _is_modis(h):
                continue
            cell = _cell(h)
            if cell not in counted:
                own = days.get(cell, set())
                near: set[date] = set().union(
                    *(days.get((cell[0] + dy, cell[1] + dx), set()) for dy in (-1, 0, 1)
                      for dx in (-1, 0, 1))
                )  # fmt: skip
                counted[cell] = (len(own) - (today in own), len(near) - (today in near))
            if cell not in nearest:
                nearest[cell] = (
                    index.nearest_km(h.latitude, h.longitude) if index is not None else None
                )
            out[i] = _features(h, *counted[cell], nearest[cell])
        for i in batch:
            days[_cell(rows[i])].add(today)
        start = end
    return out


@dataclass(frozen=True, slots=True)
class StaticModel:
    """Gradient-boosted trees giving the probability that a detection is static.

    Each tree is a list of nodes: ``[feature, threshold, missing_left, left,
    right]`` for a split (``x <= threshold`` goes left, a missing value goes
    left when ``missing_left``), ``[value]`` for a leaf. The probability is
    the logistic of ``baseline`` plus the leaves reached.
    """

    baseline: float
    trees: tuple[tuple[tuple[float, ...], ...], ...]
    threshold: float
    features: tuple[str, ...] = STATIC_FEATURES
    meta: dict[str, Any] = field(default_factory=dict)

    def raw(self, features: StaticFeatures) -> float:
        """The log-odds of :meth:`probability`."""
        x = features.values()
        total = self.baseline
        for tree in self.trees:
            node = tree[0]
            while len(node) > 1:
                value = x[int(node[0])]
                missing = value is None or math.isnan(value)
                go_left = node[2] != 0 if missing else value <= node[1]  # type: ignore[operator]
                node = tree[int(node[3] if go_left else node[4])]
            total += node[0]
        return total

    def probability(self, features: StaticFeatures | None) -> float | None:
        """The probability that the detection is a static source; ``None`` with no features."""
        if features is None:
            return None
        return 1.0 / (1.0 + math.exp(-self.raw(features)))

    def probabilities(
        self,
        hotspots: Iterable[Hotspot],
        *,
        history: Iterable[Hotspot] = (),
        mask: StaticMask | None = None,
    ) -> list[float | None]:
        """:meth:`probability` of each hotspot, by :func:`static_features`."""
        return [self.probability(f) for f in static_features(hotspots, history=history, mask=mask)]

    def label(
        self,
        hotspots: Iterable[Hotspot],
        *,
        history: Iterable[Hotspot] = (),
        mask: StaticMask | None = None,
        threshold: float | None = None,
        overwrite: bool = False,
        spare_frp_mw: float | None = None,
    ) -> list[Hotspot]:
        """The hotspots, ``type`` 2 where the probability reaches ``threshold``.

        ``threshold`` defaults to the model's own (chosen on the training
        countries, see the model card). As :meth:`StaticMask.label
        <firms_client.StaticMask.label>`: only rows without ``type`` change
        unless ``overwrite``, and a detection with an FRP of at least
        ``spare_frp_mw`` is left alone. A row with no probability (MODIS)
        is left alone too.
        """
        cut = self.threshold if threshold is None else threshold
        rows = list(hotspots)
        found = self.probabilities(rows, history=history, mask=mask)
        out = []
        for h, p in zip(rows, found, strict=True):
            keep = (
                (h.detection_type is not None and not overwrite)
                or (spare_frp_mw is not None and h.frp_mw is not None and h.frp_mw >= spare_frp_mw)
                or p is None
                or p < cut
            )
            out.append(h if keep else replace(h, detection_type=STATIC_LAND_SOURCE))
        return out

    def to_json(self) -> dict[str, Any]:
        """A JSON-ready form; :meth:`from_json` reads it back."""
        return {
            "format": _FORMAT,
            "features": list(self.features),
            "baseline": self.baseline,
            "threshold": self.threshold,
            "meta": self.meta,
            "trees": [[list(node) for node in tree] for tree in self.trees],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> StaticModel:
        """The model :meth:`to_json` wrote."""
        if data.get("format") != _FORMAT:
            raise ValueError(f"unknown static model format {data.get('format')!r}")
        if tuple(data["features"]) != STATIC_FEATURES:
            raise ValueError(f"the model reads other features: {data['features']!r}")
        return cls(
            baseline=float(data["baseline"]),
            trees=tuple(tuple(tuple(node) for node in tree) for tree in data["trees"]),
            threshold=float(data["threshold"]),
            meta=dict(data.get("meta", {})),
        )

    def save(self, path: Path) -> Path:
        """Write the model as JSON; returns ``path``."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_json(), separators=(",", ":")), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> StaticModel:
        """Read a model :meth:`save` wrote."""
        return cls.from_json(json.loads(path.read_text(encoding="utf-8")))


@cache
def static_model() -> StaticModel:
    """The model shipped with the package (``data/static_model.json``)."""
    text = files("firms_client").joinpath("data", "static_model.json").read_text(encoding="utf-8")
    return StaticModel.from_json(json.loads(text))


def _cell(h: Hotspot) -> tuple[int, int]:
    return math.floor(h.latitude / _CELL_DEG), math.floor(h.longitude / _CELL_DEG)


def _is_modis(h: Hotspot) -> bool:
    return (h.instrument or "").strip().upper().startswith("MODIS")


def _features(h: Hotspot, own: int, near: int, static_km: float | None) -> StaticFeatures:
    diff = (
        h.brightness_k - h.brightness_t5_k
        if h.brightness_k is not None and h.brightness_t5_k is not None
        else None
    )
    night = (h.daynight or "").strip().upper()
    return StaticFeatures(
        frp_mw=h.frp_mw,
        brightness_k=h.brightness_k,
        bt_diff_k=diff,
        day=1.0 if night == "D" else 0.0 if night == "N" else None,
        scan_km=h.scan_km,
        track_km=h.track_km,
        fire_days_cell=float(own),
        fire_days_near=float(near),
        static_km=static_km,
    )


def stack(features: Sequence[StaticFeatures]) -> list[list[float]]:
    """The features as rows of floats, ``NaN`` for not measured: for training tools."""
    return [[math.nan if v is None else v for v in f.values()] for f in features]
