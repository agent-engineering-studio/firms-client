from __future__ import annotations

import json
from datetime import date

import pytest

import firms_client as firms
from firms_client import (
    ACTIVE_VOLCANO,
    STATIC_LAND_SOURCE,
    VOLCANO_RADIUS_KM,
    FireEvent,
    MaskRules,
    StaticMask,
    Volcano,
    active_volcanoes,
    build_static_mask,
    bulletin_facts,
    cell_stats,
    classify_burning,
    near_volcano,
    note_facts,
    note_text,
    select,
    trust,
)
from firms_client import facts as answers
from firms_client.cells import DegreeGrid

from .test_events import spot

#: The 2025 lava flow, 3.5 km south-west of Etna's summit (benchmark case ``etna``).
FLOW = (37.731, 14.965)
#: 10 km south of the summit: the flanks, where the land burns as wildfires do.
FLANK = (37.658, 14.999)


class Natural:
    def shares(self, latitude: float, longitude: float, radius_m: float) -> dict[int, float]:
        return {10: 0.86, 60: 0.14}


def flow(n: int = 4, kind: int | None = 0) -> list[firms.Hotspot]:
    return [spot(FLOW[0], FLOW[1] + 0.001 * i, day=i, kind=kind) for i in range(n)]


def test_the_list_is_the_volcanoes_active_since_2012() -> None:
    found = {v.name: v for v in active_volcanoes()}
    assert len(found) >= 150
    assert {"Etna", "Stromboli"} <= found.keys()
    assert "Vesuvius" not in found and "Vulcano" not in found  # 1944, 1890
    assert all(v.last_eruption >= 2012 for v in found.values())
    assert found["Etna"].number == 211060 and found["Etna"].country == "Italy"


def test_near_volcano_finds_the_nearest_within_the_radius() -> None:
    near = near_volcano(*FLOW)
    assert near is not None and near.volcano.name == "Etna"
    assert 3.0 < near.distance_km < 3.6
    assert near.describe() == "near an active volcano (Etna, 3.5 km from the summit)"
    as_dict = near.as_dict()
    assert as_dict["gvp_number"] == 211060 and "Global Volcanism Program" in str(as_dict["source"])
    assert near_volcano(*FLANK) is None
    assert near_volcano(*FLANK, radius_km=12) is not None
    assert near_volcano(40.821, 14.426) is None  # Vesuvius is not active
    assert near_volcano(45.0, 9.0) is None


def test_a_list_of_your_own() -> None:
    mine = (Volcano(1, "Test", "Nowhere", 10.0, 10.0, 2020),)
    assert near_volcano(10.01, 10.0, volcanoes=mine) is not None
    assert near_volcano(*FLOW, volcanoes=mine) is None


def test_select_drops_detections_near_an_active_volcano_whatever_their_type() -> None:
    rows = [*flow(kind=0), *flow(kind=None), spot(*FLANK, kind=0)]
    kept = select(rows)
    assert [(h.latitude, h.longitude) for h in kept] == [FLANK]
    assert len(select(rows, volcano_km=None)) == 9
    assert len(select(rows, vegetation_only=False)) == 9
    assert len(select(rows, volcano_km=12)) == 0
    assert VOLCANO_RADIUS_KM == 8.0


def test_the_mask_says_volcanic_near_an_active_volcano() -> None:
    mask = build_static_mask(flow(n=5, kind=0))  # a cell the archives saw burning as vegetation
    verdict = mask.verdict_at(*FLOW)
    assert verdict is not None and verdict.detection_type == ACTIVE_VOLCANO
    assert verdict.reason == "volcanic" and verdict.fire_days is None
    assert verdict.volcano is not None and verdict.volcano.volcano.name == "Etna"
    assert verdict.describe().startswith("near an active volcano (Etna")
    assert mask.verdict_at(*FLANK) is None
    labelled = mask.label(flow(kind=None))
    assert {h.detection_type for h in labelled} == {ACTIVE_VOLCANO}
    off = StaticMask(cells={}, rules=MaskRules(volcano_km=None))
    assert off.verdict_at(*FLOW) is None


def test_a_static_cell_keeps_its_own_verdict_near_a_volcano() -> None:
    mask = build_static_mask(flow(n=5, kind=2))
    verdict = mask.verdict_at(*FLOW)
    assert verdict is not None and verdict.reason == "labelled"
    assert verdict.detection_type == STATIC_LAND_SOURCE
    assert verdict.describe().startswith("static land source: 5 fire-days over 1 years")


def test_the_radius_is_saved_with_the_mask_and_old_masks_read_the_default() -> None:
    mask = build_static_mask(flow(n=5, kind=2), MaskRules(volcano_km=3.0))
    back = StaticMask.from_json(json.loads(json.dumps(mask.to_json())))
    assert back.rules.volcano_km == 3.0
    old = mask.to_json()
    del old["rules"]["volcano_km"]
    assert StaticMask.from_json(old).rules.volcano_km == VOLCANO_RADIUS_KM


def test_classify_burning_says_volcanic_whatever_the_land() -> None:
    event = FireEvent.of(flow())
    verdict = classify_burning(event, Natural())
    assert verdict.kind == "volcanic"
    assert (
        verdict.reason
        == "100% of the hotspots near an active volcano (Etna, 3.3 km from the summit)"
    )
    assert verdict.shares["tree_cover"] == 0.86 and verdict.sampled == 4
    assert classify_burning(event, Natural(), volcano_km=None).kind == "wildfire"
    flank = FireEvent.of([*flow(n=1), *(spot(*FLANK, day=i) for i in range(2))])
    assert classify_burning(flank, Natural()).kind == "wildfire"  # 1 of 3 near the volcano


def test_bulletin_facts_say_near_an_active_volcano() -> None:
    event = FireEvent.of(flow())
    facts = bulletin_facts(event, mask=build_static_mask([]))
    assert facts["volcano"]["name"] == "Etna" and facts["volcano"]["share_of_event"] == 1.0
    assert any("near an active volcano (Etna)" in c for c in facts["caveats"])
    assert facts["static_source"]["reason"] == "volcanic"
    assert facts["static_source"]["type"] == "active_volcano"
    assert facts["static_source"]["archive_fire_days"] is None
    json.dumps(facts)
    off = bulletin_facts(event, volcano_km=None)
    assert off["volcano"] is None and off["static_source"] is None
    assert bulletin_facts(FireEvent.of([spot(*FLANK)]))["volcano"] is None


def test_trust_and_cells_give_the_volcano_as_the_reason() -> None:
    mask = build_static_mask([])
    found = trust(*FLOW, mask=mask)
    assert found.score == 0.0 and found.reasons[0].startswith("near an active volcano (Etna")
    grid = DegreeGrid(0.01)
    stats = cell_stats(flow(), grid, mask=mask)
    (cell,) = stats.values()
    assert not cell.measured and cell.reason is not None
    assert cell.reason.startswith("near an active volcano (Etna")


def test_area_and_note_facts_count_the_detections_near_a_volcano() -> None:
    rows = [*flow(), *flow(n=1, kind=1), spot(*FLANK, kind=0)]
    box = (14.9, 37.6, 15.1, 37.8)
    found = answers.area(rows, box, start=date(2025, 7, 1), end=date(2025, 7, 31), product="x")
    assert found["fires"] == 1
    assert found["volcano"]["detections"] == 4 and found["volcano"]["volcanoes"] == ["Etna"]
    assert any("near an active volcano (Etna)" in n for n in found["notes"])
    one = answers.area(flow(n=1), box, start=date(2025, 7, 1), end=date(2025, 7, 31), product="x")
    assert one["volcano"]["note"].startswith("1 detection is near")
    none = answers.area(None, box, start=date(2025, 7, 1), end=date(2025, 7, 31), product="x")
    assert none["volcano"] is None

    facts = note_facts(rows, box, start=date(2025, 7, 1), end=date(2025, 7, 31), product="x")
    assert "4 detections are near an active volcano (Etna)" in note_text(facts)
    assert "4 rilevazioni sono vicine a un vulcano attivo (Etna)" in note_text(facts, "it")
    assert firms.check_text(note_text(facts), facts) == []


@pytest.mark.parametrize("kind", [1, 2, 3])
def test_rows_typed_static_are_not_counted_as_near_a_volcano(kind: int) -> None:
    box = (14.9, 37.6, 15.1, 37.8)
    found = answers.area(
        flow(kind=kind), box, start=date(2025, 7, 1), end=date(2025, 7, 31), product="x"
    )
    assert found["volcano"] is None
