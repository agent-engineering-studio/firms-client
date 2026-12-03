from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from firms_client import (
    Place,
    anomaly,
    build_static_mask,
    bulletin_facts,
    check_grounding,
    cluster,
    draft_bulletin,
    nearest_places,
)
from firms_client.bulletin import BULLETIN_SCHEMA, SYSTEM_PROMPT, bearing, distance_km

from .test_events import spot

PLACES = [
    Place("Caltanissetta", 37.4901, 14.0629, "town"),
    Place("Enna", 37.5670, 14.2795),
    Place("Ragusa", 36.9269, 14.7255),
]


def event() -> Any:
    rows = [
        spot(37.21, 14.276, time=1123, frp=94.51, sat="N"),
        spot(37.212, 14.278, time=1124, frp=40.0, sat="N"),
        spot(37.214, 14.279, day=1, time=124, frp=12.3, sat="1"),
    ]
    (e,) = cluster(rows)
    return e


def test_distance_and_bearing() -> None:
    assert distance_km(0, 0, 0, 1) == pytest.approx(111.2, abs=0.1)
    assert bearing(0, 0, 1, 0) == "N" and bearing(0, 0, 0, 1) == "E"
    assert bearing(0, 0, -1, -1) == "SW" and bearing(0, 0, 1, -1) == "NW"
    near = nearest_places(37.21, 14.277, PLACES, k=2)
    assert [p["name"] for p in near] == ["Caltanissetta", "Enna"]
    assert near[0] == {
        "name": "Caltanissetta",
        "kind": "town",
        "distance_km": 36.4,
        "direction": "SE",
    }
    assert near[1]["kind"] is None


def test_facts_carry_the_event_places_season_and_caveats() -> None:
    season = anomaly({2023: 10, 2024: 20, 2025: 30}, 2025)
    facts = bulletin_facts(
        event(),
        places=PLACES,
        anomaly=season,
        source="VIIRS_SNPP_NRT",
        region="Sicily",
        season_of="vegetation-fire detections in Italy in July",
    )
    assert facts["season"]["of"] == "vegetation-fire detections in Italy in July"
    e = facts["event"]
    assert e["hotspots"] == 3 and e["peak_frp_mw"] == 94.51 and e["overpasses"] == 3
    assert e["first_seen_utc"] == "2025-07-22T11:23Z" and e["last_seen_utc"] == "2025-07-23T01:24Z"
    assert e["satellites"] == ["1", "N"] and e["day_detections"] == 3
    assert facts["season"]["rank"] == 1 and facts["static_source"] is None
    assert facts["region"] == "Sicily" and len(facts["nearest_places"]) == 3
    assert "NASA" in facts["attribution"] and len(facts["caveats"]) == 3
    json.dumps(facts)


def test_a_static_source_is_named_in_the_facts() -> None:
    factory = [spot(37.21, 14.276 + 0.0001 * i, day=-10 - i, kind=2) for i in range(5)]
    mask = build_static_mask(factory)
    facts = bulletin_facts(event(), mask=mask)
    assert facts["static_source"]["type"] == "static_land_source"
    assert facts["static_source"]["reason"] == "labelled"
    assert 0 < facts["static_source"]["share_of_event"] <= 1
    assert any("static heat source" in c for c in facts["caveats"])
    assert bulletin_facts(event(), mask=build_static_mask([]))["static_source"] is None


GOOD: dict[str, Any] = {
    "headline": "Incendio a 36 km SE di Caltanissetta",
    "body": (
        "Dal 2025-07-22 alle 11:23 UTC, 3 rilevamenti con picco di 94,5 MW e circa 150 MW "
        "in totale, visti in 3 passaggi; il luglio più attivo su 3 anni."
    ),
    "key_facts": ["Picco 94.51 MW", "Totale 146.81 MW", "1st of 3 years"],
    "places_mentioned": ["Caltanissetta", "Sicily"],
    "caveats": ["Da confermare a terra."],
}


def facts() -> dict[str, Any]:
    season = anomaly({2023: 10, 2024: 20, 2025: 30}, 2025)
    return bulletin_facts(event(), places=PLACES, anomaly=season, region="Sicily")


def test_grounding_accepts_facts_and_their_roundings() -> None:
    assert check_grounding(GOOD, facts()) == []


def test_grounding_rejects_invented_numbers_and_places() -> None:
    bad = {
        **GOOD,
        "body": GOOD["body"] + " Evacuati 300 residenti, 45 ettari bruciati.",
        "places_mentioned": [*GOOD["places_mentioned"], "Corleone"],
    }
    problems = check_grounding(bad, facts())
    assert problems == [
        "number '300' is not in the facts",
        "number '45' is not in the facts",
        "place 'Corleone' is not in the facts",
    ]
    assert check_grounding({"headline": "x"}, facts())[0].startswith("missing field")


def test_number_formats() -> None:
    from firms_client.bulletin import _to_number

    assert _to_number("1,945.67") == 1945.67
    assert _to_number("1.945,67") == 1945.67
    assert _to_number("94,5") == 94.5
    assert _to_number("1.945") == 1945
    assert _to_number("1,945") == 1945
    assert _to_number("3'308") == 3308
    assert _to_number("2025-07-22") is None
    assert _to_number("-3") == -3 and _to_number("\u22120,4") == -0.4
    assert _to_number("1\u202f249") == 1249 and _to_number("1\u00a0249,4") == 1249.4
    assert _to_number("1.2.3,4.5") is None


def test_grounding_takes_the_places_of_the_season_scope() -> None:
    f = facts()
    f["season"]["of"] = "vegetation-fire detections in all of Italy in July"
    draft = {**GOOD, "places_mentioned": ["Caltanissetta", "Italy"]}
    assert check_grounding(draft, f) == []
    stray = {**GOOD, "places_mentioned": ["Ital", "", "Corleone"]}
    assert check_grounding(stray, f) == [
        "place 'Ital' is not in the facts",
        "place '' is not in the facts",
        "place 'Corleone' is not in the facts",
    ]


def test_grounding_reads_shares_as_percentages() -> None:
    """Found live (#24): every first-draft problem of Opus 5.5 was a share as a percentage."""
    f = {**facts(), "land_cover": {"grassland": 0.463, "shrubland": 0.065, "tree_cover": 0.285}}
    ok = {**GOOD, "body": "Prateria 46%, arbusteto 6,5%, bosco circa 29% (46,3%)."}
    assert check_grounding(ok, f) == []
    assert check_grounding({**GOOD, "body": "Prateria 47%."}, f) == [
        "number '47' is not in the facts"
    ]


def test_grounding_reads_times_dates_and_years_in_other_formats() -> None:
    ok = {
        **GOOD,
        "body": "Visto il 22.07.2025 alle 11.23 UTC, l'ultima volta il 23/07 alle 1:24 "
        "(luglio '25), il 1° di 3 anni; robust z \u22121,2 o -1.2.",
    }
    f = facts()
    f["season"]["robust_z"] = -1.22
    assert check_grounding(ok, f) == []
    bad = {**GOOD, "body": "Visto il 21.07.2025 alle 11.25 UTC, nel '21; 1\u202f350 MW."}
    assert check_grounding(bad, f) == [
        "number '21.07.2025' is not in the facts",
        "number '11.25' is not in the facts",
        "number '2021' is not in the facts",
        "number '1\u202f350' is not in the facts",
    ]


def test_draft_retries_once_with_the_problems_then_gives_up() -> None:
    systems: list[str] = []
    answers = [{**GOOD, "body": GOOD["body"] + " 999 ettari."}, GOOD]

    async def writer(system: str, facts_json: str, schema: dict[str, Any]) -> dict[str, Any]:
        systems.append(system)
        assert schema is BULLETIN_SCHEMA and json.loads(facts_json)["language"] == "it"
        return answers.pop(0)

    fixed = asyncio.run(draft_bulletin(facts(), writer, language="it"))
    assert fixed.grounded and fixed.attempts == 2 and fixed.status == "draft"
    assert systems[0] == SYSTEM_PROMPT and "number '999'" in systems[1]
    assert fixed.as_text().startswith(GOOD["headline"] + "\n\n")

    async def liar(system: str, facts_json: str, schema: dict[str, Any]) -> dict[str, Any]:
        return {**GOOD, "places_mentioned": ["Atlantis"]}

    stuck = asyncio.run(draft_bulletin(facts(), liar, retries=2))
    assert not stuck.grounded and stuck.attempts == 3
    assert stuck.problems == ["place 'Atlantis' is not in the facts"]


def test_land_cover_goes_into_the_facts() -> None:
    from firms_client import classify_burning

    class Forest:
        def shares(self, latitude: float, longitude: float, radius_m: float) -> dict[int, float]:
            return {10: 0.8, 30: 0.2}

    verdict = classify_burning(event(), Forest())
    with_land = bulletin_facts(event(), burning=verdict)
    assert with_land["land_cover"]["kind"] == "wildfire"
    assert with_land["land_cover"]["land_cover"] == {"tree_cover": 0.8, "grassland": 0.2}
    assert any("land-cover map" in c for c in with_land["caveats"])
    assert bulletin_facts(event())["land_cover"] is None
