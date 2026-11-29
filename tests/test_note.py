from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta
from typing import Any

import pytest

import firms_client as firms
from firms_client import MissingDays, check_text, note_facts, note_text, write_note

HEADER = "latitude,longitude,acq_date,acq_time,confidence,frp,type"
BOX = (13.0, 38.0, 13.5, 38.3)
#: A triangle inside the box that leaves its north-east corner out.
TRIANGLE = [(13.0, 38.0), (13.5, 38.0), (13.0, 38.3)]


def rows(*lines: str) -> list[firms.Hotspot]:
    return firms.parse_csv("\n".join([HEADER, *lines]))


FIRES = rows(
    "38.10,13.10,2022-07-25,1201,n,12.5,0",
    "38.101,13.101,2022-07-25,1330,n,40,0",
    "38.10,13.10,2022-07-26,0130,h,8,0",
    "38.25,13.45,2022-07-26,1201,n,5,0",  # in the box, outside the triangle
    "38.20,13.20,2022-07-26,1201,h,900,2",  # a plant
    "45.0,9.0,2022-07-25,1201,n,5,0",  # elsewhere
)
#: The real stretch: VIIRS S-NPP has no standard data from 27 July to 10 August 2022.
DOWN = MissingDays(
    standard={
        "VIIRS_SNPP": frozenset(date(2022, 7, 27) + timedelta(days=i) for i in range(15)),
        "VIIRS_NOAA20": frozenset({date(2022, 7, 25)}),
    },
    near_real_time={"VIIRS_SNPP": frozenset({date(2022, 7, 25)})},
)


def facts_of(found: Any = FIRES, area: Any = BOX, **kwargs: Any) -> dict[str, Any]:
    window = {"start": date(2022, 7, 24), "end": date(2022, 7, 30)} | kwargs
    return note_facts(found, area, product="viirs-snpp", **window)


def test_fires_seen_in_a_box_with_the_days_the_satellite_was_down() -> None:
    facts = facts_of(missing=DOWN)
    assert facts["verdict"] == "fires_seen"
    assert facts["window"] == {"start": "2022-07-24", "end": "2022-07-30", "days": 7}
    area = facts["area"]
    assert (area["detections"], area["fires"], area["fire_days"], area["events"]) == (5, 4, 2, 2)
    assert facts["no_data"] == {
        "known": True,
        "count": 4,
        "days": ["2022-07-27", "2022-07-28", "2022-07-29", "2022-07-30"],
        "observed_days": 3,
    }
    # No mask and no land cover: the place of each event is not measured, never 0 or 1.
    assert [e["reliability"]["score"] for e in area["largest_events"]] == [None, None]
    assert firms.note.NO_DATA_DAY in facts["notes"] and firms.facts.NOT_AN_ALERT in facts["notes"]
    json.dumps(facts)


def test_a_polygon_keeps_only_what_is_inside_it() -> None:
    facts = facts_of(area=TRIANGLE, missing=DOWN)
    assert facts["area"]["box"] == [13.0, 38.0, 13.5, 38.3]
    assert facts["polygon"] == [[13.0, 38.0], [13.5, 38.0], [13.0, 38.3]]
    assert (facts["area"]["fires"], facts["area"]["events"]) == (3, 1)
    assert facts_of()["polygon"] is None
    with pytest.raises(ValueError, match="three"):
        facts_of(area=[(13.0, 38.0), (13.5, 38.0)])


def test_the_table_of_another_satellite_or_of_near_real_time() -> None:
    assert facts_of(missing=DOWN, satellite="VIIRS_NOAA20")["no_data"]["days"] == ["2022-07-25"]
    assert facts_of(missing=DOWN, nrt=True)["no_data"]["count"] == 1
    assert facts_of(missing=MissingDays())["no_data"]["count"] == 0


def test_without_the_missing_days_the_facts_say_they_were_not_read() -> None:
    facts = facts_of()
    assert facts["no_data"] == {"known": False, "count": None, "days": None, "observed_days": None}
    assert firms.note.NO_DATA_NOT_READ in facts["notes"]
    assert "was not checked" in note_text(facts)
    assert "Non è stato controllato" in note_text(facts, "it")


def test_no_detection_is_no_fire_seen_never_no_fire() -> None:
    facts = facts_of([], missing=DOWN)
    assert facts["verdict"] == "no_fire_seen"
    assert facts["area"]["fires"] == 0 and facts["seen"]["share"] == 0.196
    text = note_text(facts)
    assert "saw no vegetation fire" in text and "No detection is not no fire" in text
    assert "20% of the fires under 30 ha" in text
    assert "On 4 of the 7 days of the window (2022-07-27 to 2022-07-30) VIIRS_SNPP" in text
    larger = note_text(facts_of([], missing=DOWN, area_ha=50))
    assert "58% of the fires of 30 to 100 ha" in larger
    assert "of 1000 ha or more" in note_text(facts_of([], area_ha=5000))


def test_a_window_with_no_day_of_data_is_not_measured() -> None:
    facts = facts_of([], start=date(2022, 7, 28), end=date(2022, 8, 5), missing=DOWN)
    assert facts["verdict"] == "not_measured"
    assert facts["no_data"]["observed_days"] == 0
    assert firms.facts.NOT_MEASURED in facts["notes"]
    text = note_text(facts, "it")
    assert "non c'è niente di misurato" in text and "In 9 dei 9 giorni" in text
    # Nothing read at all: the same verdict, with null counts.
    nothing = facts_of(None, missing=DOWN)
    assert nothing["verdict"] == "not_measured" and nothing["area"]["fires"] is None
    assert "nothing was measured" in note_text(nothing)


def test_the_window_must_not_end_before_it_starts() -> None:
    with pytest.raises(ValueError, match="before"):
        facts_of(start=date(2022, 8, 1), end=date(2022, 7, 1))


class Land:
    """Forest everywhere, or a town."""

    def __init__(self, cover: int) -> None:
        self.cover = cover

    def shares(self, latitude: float, longitude: float, radius_m: float) -> dict[int, float]:
        return {self.cover: 1.0}


SCATTERED = MissingDays(
    standard={"VIIRS_SNPP": frozenset({date(2022, 7, 24), date(2022, 7, 26), date(2022, 7, 30)})}
)
MANY = MissingDays(
    standard={
        "VIIRS_SNPP": frozenset(
            date(2022, 7, 1) + timedelta(days=i) for i in (0, 2, 4, 6, 8, 10, 12)
        )
    }
)
CASES = [
    facts_of(missing=DOWN),
    facts_of(),
    facts_of(area=TRIANGLE, missing=MissingDays()),
    facts_of(missing=DOWN, land=Land(10)),
    facts_of(missing=DOWN, land=Land(50)),
    facts_of(missing=SCATTERED),
    facts_of([], missing=DOWN),
    facts_of([], missing=DOWN, area_ha=50),
    facts_of([], missing=DOWN, area_ha=5000),
    facts_of([], start=date(2022, 7, 28), end=date(2022, 8, 5), missing=DOWN),
    facts_of([], start=date(2022, 7, 1), end=date(2022, 7, 20), missing=MANY),
    facts_of(None),
    facts_of(FIRES[:1], start=date(2022, 7, 25), end=date(2022, 7, 25), missing=DOWN),
]


@pytest.mark.parametrize("facts", CASES)
@pytest.mark.parametrize("lang", ["en", "it"])
def test_the_text_composed_by_code_says_only_numbers_of_the_facts(
    facts: dict[str, Any], lang: firms.note.Lang
) -> None:
    text = note_text(facts, lang)
    assert check_text(text, facts, lang=lang) == []
    assert firms.check_note(text, facts, lang) == []
    assert text.endswith("This is not an alert." if lang == "en" else "Non è un'allerta.")


def test_the_text_says_how_far_to_trust_the_place_of_the_largest_event() -> None:
    forest = note_text(facts_of(missing=DOWN, land=Land(10)))
    assert "The largest has 3 detections, from 2022-07-25 to 2022-07-26" in forest
    assert "can be read as a vegetation fire (score 1)" in forest
    town = note_text(facts_of(missing=DOWN, land=Land(50)), "it")
    assert "non si può leggere come incendio di vegetazione (punteggio 0,2)" in town
    one = note_text(
        facts_of(FIRES[:1], start=date(2022, 7, 25), end=date(2022, 7, 25), missing=DOWN)
    )
    assert "saw 1 detection of vegetation fires in the area on 1 day, in 1 event" in one
    assert "how far to trust the place is not measured" in one
    scattered = note_text(facts_of(missing=SCATTERED))
    assert "(2022-07-24, 2022-07-26, 2022-07-30)" in scattered
    assert "On 7 of the 20 days of the window VIIRS_SNPP" in note_text(CASES[10])


def writer_saying(*texts: str) -> Any:
    answers = list(texts)
    seen: list[str] = []

    async def writer(system: str, facts_json: str, schema: dict[str, Any]) -> dict[str, Any]:
        seen.append(system)
        assert schema == firms.note.NOTE_SCHEMA and json.loads(facts_json)["language"]
        return {"text": answers.pop(0)}

    writer.seen = seen  # type: ignore[attr-defined]
    return writer


GOOD = (
    "FIRMS saw 4 detections of vegetation fires on 2 days. On 4 of the 7 days the "
    "satellite had no data: a fire then is not measured. This is not an alert."
)


def test_without_a_writer_the_note_is_composed_by_code() -> None:
    facts = facts_of(missing=DOWN)
    note = asyncio.run(write_note(facts))
    assert (note.written_by, note.attempts, note.problems) == ("code", 0, [])
    assert note.text == note_text(facts)
    assert note.as_dict()["facts"] is facts


def test_a_writer_that_keeps_to_the_facts_is_used() -> None:
    note = asyncio.run(write_note(facts_of(missing=DOWN), writer_saying(GOOD)))
    assert (note.written_by, note.text, note.attempts) == ("writer", GOOD, 1)


def test_a_writer_that_invents_a_number_is_asked_again_then_replaced_by_code() -> None:
    facts = facts_of(missing=DOWN)
    invented = GOOD.replace("4 detections", "17 detections")
    writer = writer_saying(invented, GOOD)
    note = asyncio.run(write_note(facts, writer))
    assert (note.written_by, note.attempts) == ("writer", 2)
    assert "number '17' is not in the facts" in writer.seen[1]

    stubborn = asyncio.run(write_note(facts, writer_saying(invented, invented), lang="en"))
    assert stubborn.written_by == "code" and stubborn.text == note_text(facts)
    assert stubborn.problems == ["number '17' is not in the facts"] and stubborn.attempts == 2


def test_a_writer_that_leaves_out_the_days_with_no_data_is_rejected() -> None:
    facts = facts_of(missing=DOWN)
    silent = "FIRMS saw vegetation fires on 2 days. This is not an alert."
    note = asyncio.run(write_note(facts, writer_saying(silent), retries=0))
    assert note.written_by == "code"
    assert note.problems == ["the text does not say the 4 days with no data"]
    empty = asyncio.run(write_note(facts, writer_saying("  "), retries=0))
    assert empty.problems == ["the text is empty"]
    # With every day observed there is nothing to leave out.
    whole = facts_of(missing=MissingDays())
    assert asyncio.run(write_note(whole, writer_saying(silent))).written_by == "writer"
