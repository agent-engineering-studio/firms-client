"""An eval set for the grounded bulletins (#24): real events, real facts, a real model.

    uv run --all-extras python -m benchmarks.bulletins build --gazetteer cities5000.txt
    uv run --all-extras python -m benchmarks.bulletins run                # paid: Opus 5.5, medium
    uv run --all-extras python -m benchmarks.bulletins run --model claude-sonnet-5-5 --only 8
    uv run --all-extras python -m benchmarks.bulletins score              # the table, free

**The set** (``bulletins.json``): 24 events of the Italian VIIRS S-NPP
archives, 2023-2025, each with the facts :func:`firms_client.bulletin_facts`
gives: wildfires, crop burning and fires on cropland (by ESA WorldCover under
the detections), static sources (industry and Etna, by the static-source
mask), half of them with the month's anomaly, half in Italian and half in
English. The nearest places come from GeoNames (``cities5000``, places of
5,000 people or more, CC BY 4.0), so ``build`` needs that file, the archives
of ``firms init`` and the WorldCover tiles of the data directory. The facts
are stored, so ``run`` and ``score`` need none of them.

**A run** sends every case to :func:`firms_client.draft_bulletin` with a
:class:`firms_client.ClaudeWriter` (one request, two when the draft is sent
back) and saves, per case: each attempt's draft, its problems, whether it
follows ``BULLETIN_SCHEMA``, ``stop_reason``, the model that answered, the
usage and the latency, into ``bulletins-runs.json``. It needs
``ANTHROPIC_API_KEY`` and costs money (3 US cents a case on Opus 5.5 at
medium effort, 70 cents for the set, on 2026-12-03): run it only when the
maintainer says so. ``score`` reads the saved runs: grounded on the first
attempt, after the retry, the first drafts checked again by the current
``check_grounding``, problems by kind, the directions said wrong (a
heuristic: "12 km south-east of Enna" against the facts), tokens and cost.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import re
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from firms_client import (
    VIIRS_SNPP,
    FireEvent,
    Hotspot,
    Place,
    StaticMask,
    anomaly,
    archive_filename,
    bulletin_facts,
    check_grounding,
    cluster,
    default_directory,
    draft_bulletin,
    parse_csv,
    select,
)
from firms_client.bulletin import BULLETIN_SCHEMA

HERE = Path(__file__).parent
SET = HERE / "bulletins.json"
RUNS = HERE / "bulletins-runs.json"
YEARS = (2023, 2024, 2025)
BASELINE = range(2012, 2026)
SOURCE = "VIIRS_SNPP_SP"
#: US dollars per million tokens (input, output), first-party API, 2026-12.
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0)}
#: GeoNames admin1 codes of Italy.
REGIONS = {
    "01": "Abruzzo",
    "02": "Basilicata",
    "03": "Calabria",
    "04": "Campania",
    "05": "Emilia-Romagna",
    "06": "Friuli Venezia Giulia",
    "07": "Lazio",
    "08": "Liguria",
    "09": "Lombardy",
    "10": "Marche",
    "11": "Molise",
    "12": "Piedmont",
    "13": "Apulia",
    "14": "Sardinia",
    "15": "Sicily",
    "16": "Tuscany",
    "17": "Trentino-Alto Adige",
    "18": "Umbria",
    "19": "Aosta Valley",
    "20": "Veneto",
}


# --- build ------------------------------------------------------------------


def gazetteer(path: Path) -> list[tuple[Place, str]]:
    """Italian places of GeoNames ``cities5000``, with their region."""
    out = []
    with path.open(encoding="utf-8") as f:
        for row in csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
            if row[8] == "IT":
                kind = "city" if int(row[14] or 0) >= 100_000 else "town"
                place = Place(row[1], float(row[4]), float(row[5]), kind)
                out.append((place, REGIONS.get(row[10], "")))
    return out


def archive(year: int) -> list[Hotspot]:
    path = default_directory() / archive_filename(VIIRS_SNPP, year, "Italy")
    return parse_csv(path.read_text(encoding="utf-8"))


def monthly_fires() -> dict[tuple[int, int], int]:
    counts: Counter[tuple[int, int]] = Counter()
    for year in BASELINE:
        for h in select(archive(year)):
            counts[(year, h.acq_date.month)] += 1
    return dict(counts)


def region_of(event: FireEvent, places: list[tuple[Place, str]]) -> str:
    def d2(p: Place) -> float:
        return (p.latitude - event.latitude) ** 2 + (p.longitude - event.longitude) ** 2

    return min(places, key=lambda pr: d2(pr[0]))[1]


def _static_events(rows: list[Hotspot]) -> Iterable[tuple[str, FireEvent]]:
    """Industry and volcano events: the busiest day of a year at known places."""
    picks = [
        ("taranto-steelworks", (40.48, 40.55, 17.15, 17.25), 2025, {2}),
        ("priolo-refineries", (37.10, 37.30, 15.10, 15.30), 2024, {2}),
        ("gela-refinery", (37.02, 37.12, 14.20, 14.36), 2023, {2}),
        ("etna-summit", (37.70, 37.80, 14.95, 15.05), 2024, {1}),
        ("etna-lava-type0", (37.65, 37.80, 14.95, 15.10), 2025, {0}),
        ("stromboli", (38.77, 38.81, 15.19, 15.24), 2024, {1}),
    ]
    for name, (s, n, w, e), year, types in picks:
        near = [
            h
            for h in rows
            if s <= h.latitude <= n
            and w <= h.longitude <= e
            and h.acq_date.year == year
            and h.detection_type in types
        ]
        if not near:
            continue
        day = Counter(h.acq_date for h in near).most_common(1)[0][0]
        events = cluster(h for h in near if h.acq_date == day)
        if events:
            yield name, events[0]


def build(gazetteer_path: Path) -> dict[str, Any]:
    from firms_client.landcover import WorldCover, classify_burning

    places = gazetteer(gazetteer_path)
    plain = [p for p, _ in places]
    mask = StaticMask.load(default_directory() / "static-mask_viirs-snpp_Italy_2012-2025.json")
    land = WorldCover.local()
    if land is None:
        raise SystemExit("no WorldCover tiles in the data directory: run firms init")
    months = monthly_fires()
    picked: dict[str, list[tuple[str, FireEvent, Any]]] = defaultdict(list)
    wanted = {"wildfire": 9, "crop_burning": 5, "cropland_fire": 2, "mixed": 2}
    with land:
        rows_by_year = {y: archive(y) for y in YEARS}
        # The README's recipe: the largest July 2025 event in Sicily.
        july = [
            h
            for h in select(rows_by_year[2025])
            if h.acq_date.month == 7 and 36.6 <= h.latitude <= 38.4 and 12.3 <= h.longitude <= 15.7
        ]
        top = cluster(july)[0]
        picked["recipe"].append(("sicily-2025-07-largest", top, classify_burning(top, land)))
        for year in YEARS:
            events = cluster(select(rows_by_year[year]))
            per_year: Counter[str] = Counter()
            for rank, ev in enumerate(events[:400]):
                found: str | None = None
                if ev.size <= 40 or rank < 60:
                    verdict = classify_burning(ev, land)
                    found = verdict.kind
                if found in wanted and per_year[found] < wanted[found]:
                    per_year[found] += 1
                    picked[found].append((f"{found}-{year}-{rank + 1}", ev, verdict))
        for name, ev in _static_events([h for y in YEARS for h in rows_by_year[y]]):
            picked["static"].append((name, ev, None))
    chosen: list[tuple[str, str, FireEvent, Any]] = []
    chosen += [("wildfire", *c) for c in picked["recipe"]]
    for kind, n in wanted.items():
        # spread over the years: one year after the other, each in rank order
        by_year = [[c for c in picked[kind] if c[1].start.year == y] for y in YEARS]
        spread = [c for group in zip(*by_year, strict=False) for c in group]
        rest = [c for c in picked[kind] if c not in spread]
        chosen += [(kind, *c) for c in (spread + rest)[:n]]
    chosen += [("static", *c) for c in picked["static"]]
    cases = []
    for i, (kind, name, ev, burning) in enumerate(chosen):
        lang = "it" if i % 2 == 0 else "en"
        season = season_of = None
        if i % 4 in (0, 1):  # half with the month's anomaly
            month = ev.start.month
            series = {y: months.get((y, month), 0) for y in BASELINE}
            season = anomaly(series, ev.start.year)
            season_of = (
                f"vegetation-fire detections in all of Italy in {ev.start:%B}, "
                f"VIIRS S-NPP archives {BASELINE[0]}-{BASELINE[-1]}"
            )
        facts = bulletin_facts(
            ev,
            places=plain,
            mask=mask,
            anomaly=season,
            burning=burning,
            source=SOURCE,
            region=region_of(ev, places),
            season_of=season_of,
        )
        cases.append({"id": name, "kind": kind, "lang": lang, "facts": facts})
    return {
        "about": "Bulletin facts of real events, Italian VIIRS S-NPP archives (NASA FIRMS); "
        "places from GeoNames cities5000 (CC BY 4.0); land from ESA WorldCover 2021. "
        "Built by benchmarks/bulletins.py build.",
        "cases": cases,
    }


# --- run --------------------------------------------------------------------


def follows_schema(draft: dict[str, Any]) -> bool:
    """The draft has exactly the fields of BULLETIN_SCHEMA, with their types."""
    props = BULLETIN_SCHEMA["properties"]
    if set(draft) != set(props):
        return False
    for key, spec in props.items():
        if spec["type"] == "string" and not isinstance(draft[key], str):
            return False
        if spec["type"] == "array" and not (
            isinstance(draft[key], list) and all(isinstance(x, str) for x in draft[key])
        ):
            return False
    return True


def cost(model: str, usage: dict[str, Any]) -> float | None:
    price = PRICES.get(model)
    if price is None:
        return None
    tokens_in = (
        usage.get("input_tokens", 0)
        + usage.get("cache_creation_input_tokens", 0) * 1.25
        + usage.get("cache_read_input_tokens", 0) * 0.1
    )
    return float(tokens_in * price[0] + usage.get("output_tokens", 0) * price[1]) / 1e6


async def run_cases(cases: list[dict[str, Any]], model: str, effort: str) -> list[dict[str, Any]]:
    import anthropic

    from firms_client import ClaudeWriter

    calls: list[dict[str, Any]] = []

    async def on_response(response: Any) -> None:
        await response.aread()
        body = json.loads(response.content)
        calls.append(
            {
                "status": response.status_code,
                "model": body.get("model"),
                "stop_reason": body.get("stop_reason"),
                "usage": _usage(body.get("usage") or {}),
                "error": body.get("error"),
            }
        )

    http = anthropic.DefaultAsyncHttpxClient(event_hooks={"response": [on_response]})
    writer = ClaudeWriter(anthropic.AsyncAnthropic(http_client=http), model=model, effort=effort)  # type: ignore[arg-type]
    out = []
    for case in cases:
        attempts: list[dict[str, Any]] = []

        async def recording(
            system: str,
            facts_json: str,
            schema: dict[str, Any],
            facts: dict[str, Any] = case["facts"],
            attempts: list[dict[str, Any]] = attempts,
        ) -> dict[str, Any]:
            first = len(calls)
            t0 = time.perf_counter()
            draft = await writer(system, facts_json, schema)
            call = calls[-1] if len(calls) > first else {}
            usage = call.get("usage") or {}
            attempts.append(
                {
                    "latency_s": round(time.perf_counter() - t0, 2),
                    "model": call.get("model"),
                    "stop_reason": call.get("stop_reason"),
                    "usage": usage,
                    "cost_usd": cost(str(call.get("model")), usage),
                    "follows_schema": follows_schema(draft),
                    "problems": check_grounding(draft, facts),
                    "draft": draft,
                }
            )
            return draft

        try:
            bulletin = await draft_bulletin(case["facts"], recording, language=case["lang"])
            error = None
        except Exception as e:  # recorded, the run goes on
            bulletin, error = None, f"{type(e).__name__}: {e}"
        out.append(
            {
                "id": case["id"],
                "kind": case["kind"],
                "lang": case["lang"],
                "error": error,
                "grounded": bulletin.grounded if bulletin else False,
                "attempts": attempts,
            }
        )
        print(case["id"], "error" if error else ("ok" if out[-1]["grounded"] else "PROBLEMS"))
    return out


def _usage(usage: dict[str, Any]) -> dict[str, Any]:
    """The tokens that are paid for, and the thinking among the output."""
    keep = (
        "input_tokens",
        "output_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
    )
    out = {k: usage[k] for k in keep if usage.get(k)}
    thinking = (usage.get("output_tokens_details") or {}).get("thinking_tokens")
    if thinking:
        out["thinking_tokens"] = thinking
    return out


# --- score ------------------------------------------------------------------


#: Compass words, English and Italian, to the 8 points of the facts.
COMPASS = {
    "north-east": "NE", "northeast": "NE", "nord-est": "NE", "nordest": "NE",
    "south-east": "SE", "southeast": "SE", "sud-est": "SE", "sudest": "SE",
    "south-west": "SW", "southwest": "SW", "sud-ovest": "SW", "sudovest": "SW", "SO": "SW",
    "north-west": "NW", "northwest": "NW", "nord-ovest": "NW", "nordovest": "NW", "NO": "NW",
    "north": "N", "nord": "N", "south": "S", "sud": "S",
    "east": "E", "est": "E", "west": "W", "ovest": "W", "O": "W",
    **{p: p for p in ("N", "NE", "E", "SE", "S", "SW", "W", "NW")},
}  # fmt: skip
_DIRECTION = "|".join(sorted(map(re.escape, COMPASS), key=len, reverse=True))


def directions(draft: dict[str, Any], facts: dict[str, Any]) -> tuple[int, int]:
    """(right, wrong): "12 km south-east of Mazzarino" against the facts' direction.

    A heuristic of this eval, not a check of the library: it reads only "<direction>
    of/di/da <place>", and the facts' ``direction`` is where the fire is, seen
    from the place. Other phrasings are not counted.
    """
    right = wrong = 0
    text = " ".join([draft.get("headline", ""), draft.get("body", ""), *draft.get("key_facts", [])])
    names = [p["name"] for p in facts["nearest_places"]]
    for place in facts["nearest_places"]:
        name = place["name"]
        longer = [n[len(name) :] for n in names if n != name and n.startswith(name)]
        after = "".join(f"(?!{re.escape(rest)})" for rest in longer)  # Bovalino Superiore
        words = r"(?:of|from|di|da|dal|dalla|rispetto a)"
        pattern = rf"\b({_DIRECTION})\s+{words}\s+{re.escape(name)}\b{after}"
        for found in re.finditer(pattern, text, flags=re.IGNORECASE):
            word = found[1]
            point = COMPASS.get(word) or COMPASS.get(word.lower())
            if point == place["direction"]:
                right += 1
            else:
                wrong += 1
    return right, wrong


def problem_kind(problem: str) -> str:
    return problem.split(" ", 1)[0] if not problem.startswith("missing") else "field"


def summary(run: dict[str, Any], facts: dict[str, Any] | None = None) -> dict[str, Any]:
    """The numbers of a run; with ``facts`` (by case id), its first drafts checked
    again by this code's ``check_grounding``, which may be newer than the run."""
    results = run["results"]
    n = len(results)
    first = sum(1 for r in results if r["attempts"] and not r["attempts"][0]["problems"])
    after = sum(1 for r in results if r["grounded"])
    kinds_first: Counter[str] = Counter()
    kinds_left: Counter[str] = Counter()
    for r in results:
        if r["attempts"]:
            kinds_first.update(problem_kind(p) for p in r["attempts"][0]["problems"])
            kinds_left.update(problem_kind(p) for p in r["attempts"][-1]["problems"])
    attempts = [a for r in results for a in r["attempts"]]
    tokens_in = sum(a["usage"].get("input_tokens", 0) for a in attempts)
    tokens_out = sum(a["usage"].get("output_tokens", 0) for a in attempts)
    usd = sum(a["cost_usd"] or 0.0 for a in attempts)
    latencies = sorted(a["latency_s"] for a in attempts)
    compass = [0, 0]
    if facts is not None:
        for r in results:
            if r["attempts"]:
                right, wrong = directions(r["attempts"][-1]["draft"], facts[r["id"]])
                compass[0] += right
                compass[1] += wrong
    now: Counter[str] = Counter()
    first_now = None
    if facts is not None:
        first_now = 0
        for r in results:
            if r["attempts"]:
                problems = check_grounding(r["attempts"][0]["draft"], facts[r["id"]])
                first_now += not problems
                now.update(problem_kind(p) for p in problems)
    return {
        "model": run["model"],
        "effort": run["effort"],
        "cases": n,
        "errors": sum(1 for r in results if r["error"]),
        "schema_ok": sum(1 for a in attempts if a["follows_schema"]),
        "requests": len(attempts),
        "grounded_first": first,
        "grounded_after_retry": after,
        "grounded_first_rechecked": first_now,
        "problems_first_rechecked": dict(now),
        "problems_first": dict(kinds_first),
        "problems_left": dict(kinds_left),
        "stop_reasons": dict(Counter(str(a["stop_reason"]) for a in attempts)),
        "served_by": dict(Counter(str(a["model"]) for a in attempts)),
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "cost_usd": round(usd, 4),
        "cost_per_bulletin_usd": round(usd / n, 4) if n else None,
        "latency_median_s": latencies[len(latencies) // 2] if latencies else None,
        "latency_max_s": latencies[-1] if latencies else None,
        "directions_right": compass[0],
        "directions_wrong": compass[1],
    }


def table(runs: list[dict[str, Any]], facts: dict[str, Any]) -> str:
    head = (
        "| model | effort | cases | grounded 1st | after retry | 1st, checked again "
        "| problems 1st | left | directions wrong | output tokens | $ / bulletin | median s |\n"
        "|---|---|---:|---:|---:|---:|---|---|---:|---:|---:|---:|"
    )
    lines = [head]
    for run in runs:
        s = summary(run, facts)
        lines.append(
            f"| {s['model']} | {s['effort']} | {s['cases']} | {s['grounded_first']} "
            f"| {s['grounded_after_retry']} | {s['grounded_first_rechecked']} "
            f"| {_kinds(s['problems_first'])} "
            f"| {_kinds(s['problems_left'])} "
            f"| {s['directions_wrong']} of {s['directions_right'] + s['directions_wrong']} "
            f"| {s['output_tokens']:,} "
            f"| {s['cost_per_bulletin_usd']:.3f} | {s['latency_median_s']} |"
        )
    return "\n".join(lines)


def _kinds(counts: dict[str, int]) -> str:
    return ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "none"


# --- command line -------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.bulletins")
    commands = parser.add_subparsers(dest="command", required=True)
    b = commands.add_parser("build", help="the facts of every case, from the archives")
    b.add_argument("--gazetteer", type=Path, required=True, help="GeoNames cities5000.txt")
    r = commands.add_parser("run", help="draft every bulletin with Claude (paid)")
    r.add_argument("--model", default="claude-opus-5-5")
    r.add_argument("--effort", default="medium")
    r.add_argument("--only", type=int, help="the first N cases")
    r.add_argument("--ids", nargs="*", help="these cases only")
    r.add_argument("--note", default="", help="what is different in this run")
    scored = commands.add_parser("score", help="the table of the saved runs")
    scored.add_argument("--only", type=int, help="the first N cases of every run")
    args = parser.parse_args(argv)
    if args.command == "build":
        data = build(args.gazetteer)
        SET.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{len(data['cases'])} cases:", dict(Counter(c["kind"] for c in data["cases"])))
        return 0
    if args.command == "run":
        cases = json.loads(SET.read_text(encoding="utf-8"))["cases"]
        if args.ids:
            cases = [c for c in cases if c["id"] in args.ids]
        if args.only:
            cases = cases[: args.only]
        results = asyncio.run(run_cases(cases, args.model, args.effort))
        runs = json.loads(RUNS.read_text(encoding="utf-8")) if RUNS.exists() else []
        run = {"model": args.model, "effort": args.effort, "note": args.note, "results": results}
        runs.append(run)
        RUNS.write_text(json.dumps(runs, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps(summary(run), indent=1))
        return 0
    runs = json.loads(RUNS.read_text(encoding="utf-8")) if RUNS.exists() else []
    cases = json.loads(SET.read_text(encoding="utf-8"))["cases"]
    if args.only:
        first = {c["id"] for c in cases[: args.only]}
        runs = [{**run, "results": [r for r in run["results"] if r["id"] in first]} for run in runs]
    print(table(runs, {c["id"]: c["facts"] for c in cases}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
