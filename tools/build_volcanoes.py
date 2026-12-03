"""Build ``src/firms_client/data/volcanoes.csv``: the volcanoes that erupted since a year.

The source is the Smithsonian Global Volcanism Program, *Volcanoes of the
World*, Holocene volcano list, read from its public WFS layer
``GVP-VOTW:Smithsonian_VOTW_Holocene_Volcanoes`` (the service declares no
access constraints and no fees). Only the number, name, country, position
and last eruption year of each volcano are kept, for those whose last known
eruption is in ``--since`` or later (default 2012, the first year of the
VIIRS archives). Cite: Global Volcanism Program, Smithsonian Institution,
Volcanoes of the World, https://volcano.si.edu.

    uv run python tools/build_volcanoes.py [--since 2012]
"""

from __future__ import annotations

import argparse
import csv
import io
from datetime import UTC, datetime
from pathlib import Path

import httpx

WFS = (
    "https://webservices.volcano.si.edu/geoserver/GVP-VOTW/ows?service=WFS&version=2.0.0"
    "&request=GetFeature&typeName=GVP-VOTW:Smithsonian_VOTW_Holocene_Volcanoes"
    "&outputFormat=csv"
)
OUT = Path(__file__).parent.parent / "src" / "firms_client" / "data" / "volcanoes.csv"


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--since", type=int, default=2012)
    args = parser.parse_args()
    text = httpx.get(WFS, timeout=120).raise_for_status().text
    kept = []
    for row in csv.DictReader(io.StringIO(text)):
        year = row["Last_Eruption_Year"].strip()
        if not year.lstrip("-").isdigit() or int(year) < args.since:
            continue
        kept.append(
            [
                int(row["Volcano_Number"]),
                row["Volcano_Name"].strip(),
                row["Country"].strip(),
                round(float(row["Latitude"]), 3),
                round(float(row["Longitude"]), 3),
                int(year),
            ]
        )
    kept.sort()
    with OUT.open("w", encoding="utf-8", newline="") as f:
        f.write(
            "# Global Volcanism Program, Smithsonian Institution: Volcanoes of the World, "
            f"Holocene volcano list (WFS), retrieved {datetime.now(UTC).date()}; "
            f"volcanoes with a known eruption in {args.since} or later. https://volcano.si.edu\n"
        )
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["number", "name", "country", "latitude", "longitude", "last_eruption"])
        writer.writerows(kept)
    print(f"{len(kept)} volcanoes -> {OUT}")


if __name__ == "__main__":
    main()
