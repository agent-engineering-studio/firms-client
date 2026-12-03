from __future__ import annotations

import csv
import io
from datetime import date
from typing import Any

import pytest

from firms_client import (
    MODIS,
    TRAINING_COLUMNS,
    DegreeGrid,
    Hotspot,
    LaeaGrid,
    MaskRules,
    MissingDays,
    StaticMask,
    TrainingBalance,
    build_training_set,
    day_observed,
    grid_cells,
    write_training_csv,
)
from firms_client.mask import CellVerdict
from firms_client.training import default_cell_id

GRID = DegreeGrid(step=0.1)
JULY = date(2024, 7, 1)


def hotspot(
    lat: float, lon: float, day: int, kind: int | None = 0, frp: float | None = 5.0
) -> Hotspot:
    return Hotspot(lat, lon, date(2024, 7, day), 1200, "n", frp, 330.0, "D", "N", "VIIRS", kind)


class Land:
    """Cropland east of 16.5, woods west of it."""

    def shares(self, latitude: float, longitude: float, radius_m: float) -> dict[int, float]:
        return {40: 0.9, 30: 0.1} if longitude > 16.5 else {10: 1.0}


def table(rows: list[Hotspot], **kwargs: Any) -> list[dict[str, Any]]:
    kwargs.setdefault("cells", [(410, 164), (410, 166)])
    return list(build_training_set(rows, grid=GRID, start=JULY, end=date(2024, 7, 3), **kwargs))


def test_a_row_per_cell_per_day_with_fires_counted() -> None:
    rows = [
        hotspot(41.05, 16.45, 1, frp=4.0),
        hotspot(41.06, 16.46, 1, frp=None),
        hotspot(41.05, 16.65, 2),
        hotspot(41.05, 16.45, 2, kind=2),  # a static source: not a fire
        hotspot(41.05, 16.45, 2, kind=None),  # untyped: not counted by default
        hotspot(41.05, 16.45, 9),  # outside the period
        hotspot(45.0, 9.0, 1),  # outside the cells
    ]
    out = table(rows)
    assert len(out) == 6
    assert list(out[0]) == list(TRAINING_COLUMNS)
    assert [(r["date"].day, r["cell_id"], r["fire"]) for r in out] == [
        (1, "410_164", 1),
        (1, "410_166", 0),
        (2, "410_164", 0),
        (2, "410_166", 1),
        (3, "410_164", 0),
        (3, "410_166", 0),
    ]
    first = out[0]
    assert first["detections"] == 2 and first["frp_mw_sum"] == 4.0 and first["observed"] is True
    assert first["lat"] == pytest.approx(41.05) and first["lon"] == pytest.approx(16.45)
    assert out[1]["detections"] == 0 and out[1]["frp_mw_sum"] == 0.0
    no_frp = table([hotspot(41.05, 16.45, 1, frp=None)])[0]
    assert no_frp["fire"] == 1 and no_frp["frp_mw_sum"] is None
    untyped = table([hotspot(41.05, 16.45, 1, kind=None)], include_untyped=True)[0]
    assert untyped["fire"] == 1


def test_days_with_no_data_are_not_observed_never_zero() -> None:
    missing = MissingDays(standard={"VIIRS_SNPP": frozenset({date(2024, 7, 2)})})
    out = table([hotspot(41.05, 16.45, 1)], missing=missing)
    day2 = [r for r in out if r["date"] == date(2024, 7, 2)]
    assert all(
        r["observed"] is False
        and r["fire"] is None
        and r["detections"] is None
        and r["frp_mw_sum"] is None
        for r in day2
    )
    assert [r["observed"] for r in out if r["date"] != date(2024, 7, 2)] == [True] * 4


def test_observed_by_product_day_and_latitude() -> None:
    assert not day_observed(date(2012, 1, 19), 41.0)
    assert day_observed(date(2012, 1, 20), 0.0)
    terra = MissingDays(standard={"MODIS_TERRA": frozenset({JULY})})
    both = MissingDays(standard={"MODIS_TERRA": frozenset({JULY}), "MODIS_AQUA": frozenset({JULY})})
    assert day_observed(JULY, 41.0, product=MODIS, missing=terra)  # Aqua had data
    assert not day_observed(JULY, 41.0, product=MODIS, missing=both)
    assert not day_observed(JULY, 10.0, product=MODIS)  # gaps between swaths
    assert day_observed(JULY, -40.0, product=MODIS)
    out = list(
        build_training_set(
            [], grid=GRID, start=JULY, end=JULY, cells=[(100, 0), (400, 0)], product=MODIS
        )
    )
    assert [r["observed"] for r in out] == [False, True]


def test_the_mask_drops_static_sources_typed_as_fires() -> None:
    mask = StaticMask(
        cells={(4105, 1645): CellVerdict(2, "persistent", 400, 300, 12, 12, 0.0)},
        rules=MaskRules(),
    )
    rows = [hotspot(41.0555, 16.4555, 1), hotspot(41.02, 16.42, 2)]
    out = table(rows, mask=mask)
    assert [r["fire"] for r in out if r["cell_id"] == "410_164"] == [0, 1, 0]


def test_land_gives_the_kind_of_the_fire_event() -> None:
    rows = [hotspot(41.05, 16.45, 1), hotspot(41.05, 16.65, 1)]
    out = table(rows, land=Land())
    assert list(out[0]) == [*TRAINING_COLUMNS, "kind"]
    assert [r["kind"] for r in out[:2]] == ["wildfire", "crop_burning"]
    assert all(r["kind"] is None for r in out[2:])
    missing = MissingDays(standard={"VIIRS_SNPP": frozenset({JULY})})
    assert table(rows, land=Land(), missing=missing)[0]["kind"] is None


def test_cells_from_a_bbox_and_their_ids() -> None:
    cells = grid_cells(GRID, (16.4, 41.0, 16.7, 41.2))
    assert cells == [(410, 164), (410, 165), (410, 166), (411, 164), (411, 165), (411, 166)]
    laea_grid = LaeaGrid(size_m=10_000)
    found = grid_cells(laea_grid, (16.0, 40.0, 17.0, 41.0))
    assert 70 < len(found) < 110
    for cell in found:
        lat, lon = laea_grid.centre(cell)
        assert 40.0 <= lat <= 41.0 and 16.0 <= lon <= 17.0
    assert default_cell_id(laea_grid, found[0]).startswith("10kmE")
    assert default_cell_id(LaeaGrid(size_m=1500), (1, 2)) == "1_2"
    assert default_cell_id(object(), "a") == "a"  # type: ignore[arg-type]
    out = list(
        build_training_set(
            [hotspot(40.5, 16.5, 1)],
            grid=laea_grid,
            start=JULY,
            end=JULY,
            bbox=(16.0, 40.0, 17.0, 41.0),
            cell_id=lambda c: f"c{c[0]}-{c[1]}",
        )
    )
    assert len(out) == len(found) and sum(r["fire"] for r in out) == 1
    assert out[0]["cell_id"].startswith("c")


def test_bad_arguments() -> None:
    with pytest.raises(ValueError, match="before start"):
        list(build_training_set([], grid=GRID, start=JULY, end=date(2024, 6, 1), cells=[]))
    with pytest.raises(ValueError, match="one of the two"):
        list(build_training_set([], grid=GRID, start=JULY, end=JULY))
    with pytest.raises(ValueError, match="west < east"):
        grid_cells(GRID, (17.0, 41.0, 16.0, 42.0))

    class Other:
        def cell_of(self, latitude: float, longitude: float) -> int:
            return 0

        def area_km2(self, cell: int) -> float:
            return 1.0

        def centre(self, cell: int) -> tuple[float, float]:
            return 0.0, 0.0

    with pytest.raises(TypeError, match="cells="):
        grid_cells(Other(), (16.0, 41.0, 17.0, 42.0))


def test_the_csv_streams_and_counts_the_balance() -> None:
    missing = MissingDays(standard={"VIIRS_SNPP": frozenset({date(2024, 7, 3)})})
    rows = table([hotspot(41.05, 16.45, 1)], missing=missing)
    out = io.StringIO()
    balance = write_training_csv(iter(rows), out)
    assert balance == TrainingBalance(rows=6, fire=1, no_fire=3, not_observed=2)
    assert balance == TrainingBalance.of(rows)
    assert balance.as_dict() == {"rows": 6, "fire": 1, "no_fire": 3, "not_observed": 2}
    assert balance.describe().startswith("6 rows: fire 1 (16.7%), no fire 3 (50%)")
    assert TrainingBalance().describe() == "0 rows"
    read = list(csv.DictReader(io.StringIO(out.getvalue())))
    assert read[0] == {
        "cell_id": "410_164",
        "lat": "41.05",
        "lon": "16.45",
        "date": "2024-07-01",
        "fire": "1",
        "detections": "1",
        "frp_mw_sum": "5.0",
        "observed": "True",
    }
    assert read[-1]["fire"] == "" and read[-1]["observed"] == "False"
    empty = io.StringIO()
    assert write_training_csv([], empty) == TrainingBalance()
    assert empty.getvalue() == ",".join(TRAINING_COLUMNS) + "\n"
    with_kind = io.StringIO()
    write_training_csv(table([hotspot(41.05, 16.45, 1)], land=Land()), with_kind)
    assert with_kind.getvalue().splitlines()[0].endswith(",observed,kind")
