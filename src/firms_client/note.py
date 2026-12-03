"""A note on what FIRMS saw in an area and a window, for whoever acts on a trigger.

An application watches an area and, when detections appear (or when someone
asks), has to tell a person what the satellite saw. :func:`note_facts`
composes the answer from what the library already measures, and nothing
else:

* ``area``: the detections, fires, fire-days and events in the area and the
  window (:func:`firms_client.facts.area`), with the reliability of the
  place of each of the largest events (:func:`firms_client.facts.place`);
* ``no_data``: the days of the window the satellite had **no data** in
  FIRMS (:func:`~firms_client.missing_days`). On such a day no detection
  says nothing: the day is not measured. VIIRS S-NPP had none from 27 July
  to 10 August 2022, in the middle of the fire season;
* ``seen``: how often FIRMS sees a fire of a given size
  (:func:`firms_client.facts.seen`): no detection is not no fire.

``verdict`` is ``fires_seen``, ``no_fire_seen`` or ``not_measured``:
nothing read, or no day of the window with data. It is never «no fire».

:func:`note_text` words the facts in a few sentences, by code. With a
writer (a language model), :func:`write_note` asks it for the text and
checks it with :func:`~firms_client.check_text`: a number that is not in
the facts, or a text that leaves out the days with no data, is rejected,
and the sentence composed by code is returned instead. The model words the
note; it never makes a number.

The area is the caller's: a box ``(west, south, east, north)`` or a polygon
as ``(longitude, latitude)`` pairs. The trigger, its thresholds and what to
do next stay with the application. Pure but for the writer: no network.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Final, Literal

from firms_client import facts as answers
from firms_client.check import check_text, numbers
from firms_client.hotspots import Hotspot
from firms_client.sources import BBox, BoxLike

if TYPE_CHECKING:
    from firms_client.landcover import LandCover
    from firms_client.mask import StaticMask
    from firms_client.service import MissingDays

Lang = Literal["en", "it"]
Area = BoxLike | Sequence[tuple[float, float]]

NO_DATA_DAY: Final = (
    "On a day the satellite had no data in FIRMS, no detection says nothing: "
    "the day is not measured, and a fire then is not absent."
)
NO_DATA_NOT_READ: Final = (
    "The days the satellite had no data were not read: a day without detections "
    "may be a day without data."
)

NOTE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
    "additionalProperties": False,
}

NOTE_PROMPT: Final = """\
You write a short note for a civil-protection operator on what the NASA FIRMS
satellites saw in an area and a window of days. The operator reads it and
decides what to do; it is never published as is.

You receive the facts as JSON. Write in the language given by "language",
3 to 6 plain sentences in "text".

- Say what was seen: detections, vegetation fires, days with fires, events,
  and the largest event with how far its place can be trusted, if given.
- If "no_data.count" is above 0, say how many days of the window the
  satellite had no data, and that on those days a fire is not measured,
  not absent. If "no_data.known" is false, say that this was not checked.
- If "verdict" is "not_measured", say that nothing was measured. Never
  write zero fires there.
- If no fire was seen, say that no detection is not no fire, with the share
  of fires of that size FIRMS sees ("seen").
- End by saying that this is not an alert.

Use only numbers that are in the facts. You may round a number, but do not
compute new ones. Do not guess a cause, the wind, people at risk or damage.
"""


def _box_and_ring(area: Area) -> tuple[BBox, list[tuple[float, float]] | None]:
    if len(area) == 4 and all(isinstance(c, int | float) for c in area):
        west, south, east, north = (float(c) for c in area)  # type: ignore[arg-type]
        return BBox(west, south, east, north), None
    ring = [(float(p[0]), float(p[1])) for p in area]  # type: ignore[index]
    if len(ring) < 3:
        raise ValueError("a polygon needs at least three (longitude, latitude) pairs")
    lons, lats = [p[0] for p in ring], [p[1] for p in ring]
    return BBox(min(lons), min(lats), max(lons), max(lats)), ring


def _inside(lon: float, lat: float, ring: Sequence[tuple[float, float]]) -> bool:
    """Even-odd rule; the ring closes itself."""
    inside = False
    x0, y0 = ring[-1]
    for x1, y1 in ring:
        if (y0 > lat) != (y1 > lat) and lon < x0 + (lat - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
        x0, y0 = x1, y1
    return inside


def note_facts(
    rows: Iterable[Hotspot] | None,
    area: Area,
    *,
    start: date,
    end: date,
    product: str,
    satellite: str = "VIIRS_SNPP",
    missing: MissingDays | None = None,
    nrt: bool = False,
    mask: StaticMask | None = None,
    land: LandCover | None = None,
    sources: Sequence[str] = (),
    area_ha: float = 0.0,
    top_events: int = 3,
) -> dict[str, Any]:
    """What FIRMS saw in ``area`` from ``start`` to ``end``, and what it could not see.

    ``rows`` are what was read (the area API, an archive), or ``None`` when
    nothing was: not measured. ``missing`` is the table of
    :func:`~firms_client.missing_days`; without it the days with no data are
    not known, and the facts say so. ``satellite`` names the column of that
    table (``VIIRS_SNPP``, ``VIIRS_NOAA20``, …) and ``nrt`` picks the
    near-real-time one. ``area_ha`` is the size of fire ``seen`` is asked
    for: by default the smallest class, the one FIRMS misses most. See the
    module.
    """
    if end < start:
        raise ValueError(f"end {end} is before start {start}")
    box, ring = _box_and_ring(area)
    if rows is not None and ring is not None:
        rows = [h for h in rows if _inside(h.longitude, h.latitude, ring)]
    found = answers.area(
        rows,
        box,
        start=start,
        end=end,
        product=product,
        sources=sources,
        mask=mask,
        land=land,
        top_events=top_events,
    )
    for item in found["largest_events"]:
        at = answers.place(item["latitude"], item["longitude"], mask=mask, land=land)
        item["reliability"] = at["reliability"]

    days = (end - start).days + 1
    lost: list[str] | None = None
    if missing is not None:
        window = (start + timedelta(days=i) for i in range(days))
        lost = [d.isoformat() for d in window if missing.missing(satellite, d, nrt=nrt)]
    observed = None if lost is None else days - len(lost)

    if found["fires"]:
        verdict = "fires_seen"
    elif not found["measured"] or observed == 0:
        verdict = "not_measured"
    else:
        verdict = "no_fire_seen"

    notes = [NO_DATA_NOT_READ if lost is None else NO_DATA_DAY]
    if verdict == "not_measured":
        notes.append(answers.NOT_MEASURED)
    return {
        "answer": "trigger_note",
        "verdict": verdict,
        "window": {"start": start.isoformat(), "end": end.isoformat(), "days": days},
        "polygon": None if ring is None else [list(p) for p in ring],
        "satellite": satellite,
        "no_data": {
            "known": lost is not None,
            "count": None if lost is None else len(lost),
            "days": lost,
            "observed_days": observed,
        },
        "area": found,
        "seen": answers.seen(area_ha),
        "licence": found["licence"],
        "notes": [*notes, answers.NOT_AN_ALERT],
    }


def _span(days: list[str]) -> tuple[str, str] | None:
    """First and last day when the days are one unbroken stretch."""
    first, last = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    return (days[0], days[-1]) if (last - first).days + 1 == len(days) else None


def _n(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _score(value: float, lang: Lang) -> str:
    text = f"{value:g}"
    return text.replace(".", ",") if lang == "it" else text


def note_text(facts: dict[str, Any], lang: Lang = "en") -> str:
    """The facts of :func:`note_facts` in a few sentences, composed by code.

    Every number in it is in the facts (:func:`~firms_client.check_text`
    finds none that is not).
    """
    it = lang == "it"
    window, found, gap, seen = facts["window"], facts["area"], facts["no_data"], facts["seen"]
    start, end, product = window["start"], window["end"], found["product"]
    out: list[str] = []

    if facts["verdict"] == "fires_seen":
        words = ("rilevazione", "rilevazioni") if it else ("detection", "detections")
        fires = _n(found["fires"], *words)
        days = _n(found["fire_days"], *(("giorno", "giorni") if it else ("day", "days")))
        events = _n(found["events"], *(("evento", "eventi") if it else ("event", "events")))
        out.append(
            f"Dal {start} al {end} FIRMS ({product}) ha visto nell'area {fires} di incendi "
            f"di vegetazione in {days}, in {events}."
            if it
            else f"From {start} to {end} FIRMS ({product}) saw {fires} of vegetation fires "
            f"in the area on {days}, in {events}."
        )
        if found["largest_events"]:
            top = found["largest_events"][0]
            score = top["reliability"]["score"]
            size = _n(top["hotspots"], *words)
            sentence = (
                f"Il più grande ha {size}, dal {top['start']} al {top['end']}"
                if it
                else f"The largest has {size}, from {top['start']} to {top['end']}"
            )
            if score is None:
                sentence += (
                    "; quanto fidarsi del posto non è misurato"
                    if it
                    else "; how far to trust the place is not measured"
                )
            elif top["reliability"]["reliable"]:
                sentence += (
                    f", in un posto dove una rilevazione si può leggere come incendio di "
                    f"vegetazione (punteggio {_score(score, lang)})"
                    if it
                    else f", at a place where a detection can be read as a vegetation fire "
                    f"(score {_score(score, lang)})"
                )
            else:
                sentence += (
                    f", in un posto dove una rilevazione non si può leggere come incendio di "
                    f"vegetazione (punteggio {_score(score, lang)})"
                    if it
                    else f", at a place where a detection cannot be read as a vegetation fire "
                    f"(score {_score(score, lang)})"
                )
            out.append(sentence + ".")
    elif facts["verdict"] == "not_measured":
        out.append(
            f"Dal {start} al {end} nell'area non c'è niente di misurato ({product}): "
            "non misurato non vuol dire nessun incendio."
            if it
            else f"From {start} to {end} nothing was measured in the area ({product}): "
            "not measured is not no fire."
        )
    else:
        out.append(
            f"Dal {start} al {end} FIRMS ({product}) non ha visto incendi di vegetazione nell'area."
            if it
            else f"From {start} to {end} FIRMS ({product}) saw no vegetation fire in the area."
        )

    volcano = found.get("volcano")
    if volcano:
        names = ", ".join(volcano["volcanoes"])
        count = volcano["detections"]
        out.append(
            f"{_n(count, 'rilevazione è vicina', 'rilevazioni sono vicine')} a un vulcano attivo "
            f"({names}): lava e bocche sono calde, e non sono contate come incendi."
            if it
            else f"{_n(count, 'detection is', 'detections are')} near an active volcano "
            f"({names}): lava and vents are hot, and they are not counted as fires."
        )

    if not gap["known"]:
        out.append(
            "Non è stato controllato se il satellite aveva dati in ogni giorno della finestra."
            if it
            else "Whether the satellite had data on every day of the window was not checked."
        )
    elif gap["count"]:
        span = _span(gap["days"])
        if it:
            when = (
                f" (dal {span[0]} al {span[1]})"
                if span and gap["count"] > 1
                else f" ({', '.join(gap['days'])})"
                if gap["count"] <= 5
                else ""
            )
            out.append(
                f"In {gap['count']} dei {window['days']} giorni della finestra{when} "
                f"{facts['satellite']} non ha dati in FIRMS: in quei giorni un incendio "
                "non è misurato, non è assente."
            )
        else:
            when = (
                f" ({span[0]} to {span[1]})"
                if span and gap["count"] > 1
                else f" ({', '.join(gap['days'])})"
                if gap["count"] <= 5
                else ""
            )
            out.append(
                f"On {gap['count']} of the {window['days']} days of the window{when} "
                f"{facts['satellite']} has no data in FIRMS: on those days a fire is "
                "not measured, not absent."
            )

    if facts["verdict"] == "no_fire_seen":
        pct = f"{100 * seen['share']:.0f}%"
        cls = seen["size_class"]
        if it:
            size = (
                f"da {cls['from_ha']:g} ettari in su"
                if cls["to_ha"] is None
                else f"sotto i {cls['to_ha']:g} ettari"
                if not cls["from_ha"]
                else f"da {cls['from_ha']:g} a {cls['to_ha']:g} ettari"
            )
            out.append(
                f"Nessuna rilevazione non vuol dire nessun incendio: in {seen['country']}, "
                f"{seen['period']}, {seen['product']} ha visto il {pct} degli incendi {size} "
                f"({seen['seen']} su {seen['perimeters']} aree bruciate)."
            )
        else:
            size = (
                f"of {cls['from_ha']:g} ha or more"
                if cls["to_ha"] is None
                else f"under {cls['to_ha']:g} ha"
                if not cls["from_ha"]
                else f"of {cls['from_ha']:g} to {cls['to_ha']:g} ha"
            )
            out.append(
                f"No detection is not no fire: in {seen['country']}, {seen['period']}, "
                f"{seen['product']} saw {pct} of the fires {size} "
                f"({seen['seen']} of {seen['perimeters']} burnt areas)."
            )
    out.append("Non è un'allerta." if it else "This is not an alert.")
    return " ".join(out)


@dataclass(frozen=True, slots=True)
class Note:
    """The facts and their text, with who worded it and what was rejected."""

    facts: dict[str, Any]
    text: str
    #: ``writer`` when the model's text passed the checks, else ``code``.
    written_by: Literal["code", "writer"] = "code"
    #: Why the writer's last text was rejected (empty when it was not, or with no writer).
    problems: list[str] = field(default_factory=list)
    attempts: int = 0

    def as_dict(self) -> dict[str, Any]:
        """JSON-ready."""
        return {
            "facts": self.facts,
            "text": self.text,
            "written_by": self.written_by,
            "problems": list(self.problems),
            "attempts": self.attempts,
        }


def check_note(text: str, facts: dict[str, Any], lang: Lang = "en") -> list[str]:
    """What is wrong with a text written from the facts of :func:`note_facts`.

    The numbers no fact gives (:func:`~firms_client.check_text`), an empty
    text, and a text that does not give the count of the days with no data
    when there are some.
    """
    if not text.strip():
        return ["the text is empty"]
    problems = [f"number {n!r} is not in the facts" for n in check_text(text, facts, lang=lang)]
    count = facts["no_data"]["count"]
    if count and count not in {n.value for n in numbers(text, lang)}:
        problems.append(f"the text does not say the {count} days with no data")
    return problems


async def write_note(
    facts: dict[str, Any],
    writer: Callable[[str, str, dict[str, Any]], Awaitable[dict[str, Any]]] | None = None,
    *,
    lang: Lang = "en",
    retries: int = 1,
) -> Note:
    """The note of the facts of :func:`note_facts`: worded by ``writer``, or by code.

    ``writer`` is any async ``(system, facts_json, schema) -> dict``, as for
    :func:`~firms_client.draft_bulletin` (:class:`~firms_client.ClaudeWriter`
    is one). Its text is checked with :func:`check_note` and asked again
    ``retries`` times; if it still strays, the text is the one composed by
    code, and ``problems`` says why. Without a writer, the text is composed
    by code.
    """
    plain = note_text(facts, lang)
    if writer is None:
        return Note(facts=facts, text=plain)
    payload = json.dumps({"language": lang, **facts}, ensure_ascii=False)
    system = NOTE_PROMPT
    attempts = 0
    while True:
        attempts += 1
        draft = await writer(system, payload, NOTE_SCHEMA)
        text = str(draft.get("text", ""))
        problems = check_note(text, facts, lang)
        if not problems:
            return Note(facts=facts, text=text, written_by="writer", attempts=attempts)
        if attempts > retries:
            return Note(facts=facts, text=plain, problems=problems, attempts=attempts)
        system = (
            NOTE_PROMPT
            + "\nYour previous text was rejected. Fix exactly these problems and change "
            + "nothing else:\n"
            + "\n".join(f"- {p}" for p in problems)
        )


__all__ = [
    "NOTE_PROMPT",
    "NOTE_SCHEMA",
    "NO_DATA_DAY",
    "NO_DATA_NOT_READ",
    "Note",
    "check_note",
    "note_facts",
    "note_text",
    "write_note",
]
