from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

import pytest

from firms_client import (
    STATIC_FEATURES,
    STATIC_LAND_SOURCE,
    StaticFeatures,
    StaticModel,
    build_static_mask,
    select,
    static_features,
    static_model,
)
from firms_client.static_model import stack

from .test_events import spot


def stump(threshold: float = 0.5) -> StaticModel:
    """One split on ``fire_days_cell`` (index 6): <= 10 is -3 (p 0.05), more is +3."""
    tree = ((6, 10.0, 0, 1, 2), (-3.0,), (3.0,))
    return StaticModel(baseline=0.0, trees=(tree,), threshold=threshold)


def features(**values: float | None) -> StaticFeatures:
    base: dict[str, float | None] = dict.fromkeys(STATIC_FEATURES, 1.0)
    base.update(values)
    return StaticFeatures(**base)  # type: ignore[arg-type]


def test_fire_days_count_the_days_before_the_row_in_the_cell_and_around() -> None:
    history = [spot(40.005, 17.005, day=-d) for d in (1, 2, 3)]  # three past days, same cell
    history += [spot(40.015, 17.005, day=-1), spot(40.015, 17.005, day=-9)]  # the next cell
    rows = [spot(40.005, 17.005, day=0), spot(40.005, 17.005, day=0), spot(40.005, 17.005, day=4)]
    first, twin, later = static_features(rows, history=history)
    assert first is not None and later is not None
    assert (first.fire_days_cell, first.fire_days_near) == (3, 4)  # day -1 counted once
    assert first == twin  # the same day does not count itself
    assert (later.fire_days_cell, later.fire_days_near) == (4, 5)  # day 0 is now history
    assert first.static_km is None  # no mask: not measured


def test_the_row_values_and_the_distance_to_the_mask() -> None:
    mask = build_static_mask([spot(40.005, 17.005, day=d, kind=2) for d in range(5)])
    row = replace(spot(40.005, 17.105), brightness_t5_k=300.0, scan_km=0.4, track_km=0.5)
    (f,) = static_features([row], mask=mask)
    assert f is not None
    assert f.static_km == pytest.approx(8.5, abs=0.1)
    assert (f.frp_mw, f.brightness_k, f.bt_diff_k, f.day) == (10.0, 330.0, 30.0, 1.0)
    assert (f.scan_km, f.track_km) == (0.4, 0.5)
    (n,) = static_features([replace(row, daynight="N", brightness_t5_k=None)])
    (u,) = static_features([replace(row, daynight=None)], mask=build_static_mask([]))
    assert n is not None and u is not None
    assert (n.day, n.bt_diff_k, u.day, u.static_km) == (0.0, None, None, None)


def test_modis_rows_have_no_features_and_no_probability() -> None:
    modis = replace(spot(40.0, 17.0), instrument="MODIS")
    assert static_features([modis]) == [None]
    model = stump()
    assert model.probabilities([modis]) == [None]
    assert model.label([replace(modis, detection_type=None)])[0].detection_type is None


def test_the_trees_add_up_to_a_logistic_probability() -> None:
    model = stump()
    assert model.probability(features(fire_days_cell=3)) == pytest.approx(1 / (1 + math.e**3))
    assert model.probability(features(fire_days_cell=30)) == pytest.approx(1 / (1 + math.e**-3))
    assert model.probability(None) is None
    # A missing value follows missing_left: here 0, so right.
    gap = StaticModel(0.0, (((8, 1.0, 0, 1, 2), (-1.0,), (1.0,)),), 0.5)
    assert gap.raw(features(static_km=None)) == 1.0
    assert gap.raw(features(static_km=math.nan)) == 1.0
    assert gap.raw(features(static_km=0.5)) == -1.0


def test_label_marks_untyped_rows_above_the_threshold() -> None:
    history = [spot(40.005, 17.005, day=-d) for d in range(1, 31)]  # 30 past days: static-like
    hot = spot(40.005, 17.005, kind=None)
    new = spot(38.0, 15.0, kind=None)
    typed = spot(40.005, 17.005, kind=0)
    model = stump()
    out = model.label([hot, new, typed], history=history)
    assert [h.detection_type for h in out] == [STATIC_LAND_SOURCE, None, 0]
    assert select(out) == [new, typed]
    assert model.label([typed], history=history, overwrite=True)[0].detection_type == 2
    assert model.label([hot], history=history, spare_frp_mw=5)[0] is hot
    assert model.label([hot], history=history, threshold=0.99)[0] is hot
    assert stump(0.99).label([hot], history=history)[0] is hot


def test_a_model_round_trips_through_json(tmp_path: Path) -> None:
    model = replace(stump(), meta={"trained_on": ["X"]})
    path = model.save(tmp_path / "m" / "model.json")
    assert StaticModel.load(path) == model
    with pytest.raises(ValueError, match="format"):
        StaticModel.from_json({**model.to_json(), "format": 99})
    with pytest.raises(ValueError, match="features"):
        StaticModel.from_json({**model.to_json(), "features": ["frp_mw"]})


def test_stack_writes_not_measured_as_nan() -> None:
    (row,) = stack([features(static_km=None)])
    assert len(row) == len(STATIC_FEATURES) and math.isnan(row[-1]) and row[0] == 1.0


def test_the_shipped_model_tells_a_flare_from_a_grass_fire() -> None:
    model = static_model()
    assert model is static_model()
    assert 0 < model.threshold < 1 and model.meta["trained_on"] == ["Italy", "Spain"]
    flare = replace(
        spot(40.005, 17.005, kind=None, frp=8.0),
        daynight="N",
        brightness_k=340.0,
        brightness_t5_k=290.0,
        scan_km=0.4,
        track_km=0.4,
    )
    history = [
        replace(flare, acq_date=flare.acq_date.replace(month=m, day=d), detection_type=2)
        for m in range(1, 7)
        for d in range(1, 29)
    ]
    mask = build_static_mask(history)
    grass = replace(spot(38.0, 15.0, kind=None, frp=12.0), brightness_t5_k=305.0)
    p_flare, p_grass = model.probabilities([flare, grass], history=history, mask=mask)
    assert p_flare is not None and p_grass is not None
    assert p_flare > model.threshold > p_grass
