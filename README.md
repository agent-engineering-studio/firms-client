<p align="center">
  <img src="https://raw.githubusercontent.com/agent-engineering-studio/firms-client/main/docs/images/banner.svg" alt="firms-client: NASA active fires in Python, with a map of 2025 VIIRS detections over Italy" width="100%">
</p>

<p align="center">
  <a href="https://github.com/agent-engineering-studio/firms-client/actions/workflows/ci.yml"><img src="https://github.com/agent-engineering-studio/firms-client/actions/workflows/ci.yml/badge.svg" alt="ci"></a>
  <a href="https://pypi.org/project/firms-client/"><img src="https://img.shields.io/pypi/v/firms-client" alt="PyPI"></a>
  <img src="https://img.shields.io/badge/python-3.12%20%7C%203.13-blue" alt="Python 3.12 | 3.13">
  <img src="https://img.shields.io/badge/typing-mypy%20strict-informational" alt="mypy strict">
  <img src="https://img.shields.io/badge/coverage-100%25-brightgreen" alt="coverage 100%">
  <a href="./LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-green" alt="Apache-2.0"></a>
</p>

**firms-client** is a small, typed, async Python library for
[NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/), the **Fire Information
for Resource Management System**: every active fire seen from space since
2000. It downloads the **open per-country archives** (no account, no key),
queries the **near-real-time area API**, and does the parsing that tells a
**vegetation fire from a steelworks**.

```python
rows = await fetch_archive(client, VIIRS_SNPP, 2025, "Italy")  # 23,349 detections, no key
fires = select(rows)  # 14,805 vegetation fires
```

One dependency: `httpx`. Website: **[agentengineering.it/firms-client](https://agentengineering.it/firms-client/)**, with the [roadmap](https://agentengineering.it/firms-client/roadmap.html).

---

## Contents

- [What is FIRMS, in 30 seconds](#what-is-firms-in-30-seconds)
- [What this library does](#what-this-library-does)
- [Who is it for](#who-is-it-for)
- [Quick start](#quick-start)
- [The page of a Comune, with Docker](#the-page-of-a-comune-with-docker)
- [Where downloads are saved](#where-downloads-are-saved)
- [Not every hotspot is a fire](#not-every-hotspot-is-a-fire)
- [How it works](#how-it-works)
- [Recipes](#recipes)
- [What the service has, and lacks](#what-the-service-has-and-lacks)
- [How far to trust it](#how-far-to-trust-it)
- [Known cases](#known-cases-what-the-library-gets-right-and-what-it-does-not)
- [The traps we already fell into](#the-traps-we-already-fell-into)
- [API at a glance](#api-at-a-glance)
- [Contributing](#contributing) · [Ideas to work on](#ideas-to-work-on)
- [Data licence and credits](#data-licence-and-credits)

---

## What is FIRMS, in 30 seconds

Several satellites look at the whole Earth a few times a day with
**thermal infrared** sensors. When a pixel is much hotter than its
surroundings, it is reported as a **hotspot**: a point with a position, a
time, a brightness temperature, a fire radiative power (FRP, in MW) and a
confidence. NASA collects them in FIRMS, a few hours after the overpass.

```mermaid
flowchart LR
    S["🛰️ MODIS (Terra, Aqua)<br/>🛰️ VIIRS (S-NPP, NOAA-20, NOAA-21)"] --> F["NASA LANCE / FIRMS<br/>hotspot detection"]
    F --> A["📦 Per-country yearly CSVs<br/>open, 2000 →"]
    F --> N["⚡ Area API<br/>1-5 days per query, MAP_KEY"]
    A -->|fetch_archive| C["firms-client<br/>parse · classify · select"]
    N -->|fetch_area| C
    C --> U["Your analysis<br/>fire history · risk models · alerts"]
```

What people use it for:

- a **fire history** of a country or region, year by year, for 26 years;
- a **wildfire trigger**: something is burning in my area right now;
- **training data** for fire-risk and burnt-area models;
- **air-quality and emissions** work, from the radiative power of each fire.

## What this library does

| | Feature | In plain words |
|---|---|---|
| 📦 | **Open yearly archives** | MODIS from 2000 and VIIRS S-NPP from 2012, per country, with **no Earthdata login and no key**. |
| 💾 | **Never download twice** | Archives are saved in a persistent data directory and read from disk next time. |
| ⚡ | **Near-real-time area API** | The last days over any bounding box, with a free MAP_KEY. |
| 🔥 | **Fire or factory?** | Every detection carries its FIRMS `type`: vegetation, volcano, industry, offshore. |
| 🎚️ | **One confidence scale** | MODIS percentages and VIIRS `l`/`n`/`h` (or `low`/`nominal`/`high`) judged by one rule. |
| 🛡️ | **Errors that look like errors** | A missing year is `None`, a bad key or an error page with HTTP 200 raises `FirmsError`. |
| 🧪 | **Pure functions too** | URLs and parsing are plain functions, if you have your own HTTP stack. |
| 🪶 | **Light** | One dependency (`httpx`), fully typed (`mypy --strict`), 100% test coverage. |

## Who is it for

- **Researchers and students** in remote sensing, ecology and climate who
  want FIRMS data in a notebook or pipeline, without the e-mail order form.
- **Data engineers** who need a repeatable national fire history.
- **Civil protection and risk teams** who want a wildfire trigger over
  their area, with industrial sources already filtered out.

It started inside [Limen](https://github.com/agent-engineering-studio/limen),
which uses the archives as the fire history of Italy and the area API as a
wildfire trigger, and was extracted so that anyone can use it.

---

## Quick start

### 1. Install

```bash
pip install firms-client
```

Python 3.12 or newer.

### 2. Download a country's year, no key needed

```python
import asyncio
from collections import Counter

import httpx

from firms_client import ARCHIVE_PRODUCTS, fetch_archive, select


async def main() -> None:
    async with httpx.AsyncClient(timeout=120) as client:
        for product in ARCHIVE_PRODUCTS:
            rows = await fetch_archive(client, product, 2025, "Italy")
            if rows is None:  # that year is not published (yet)
                continue
            fires = select(rows)  # vegetation fires, nominal confidence or better
            types = dict(sorted(Counter(r.detection_type for r in rows).items()))
            print(product.slug, len(rows), "detections", types, "->", len(fires), "fires")


asyncio.run(main())
```

```
modis 5076 detections {0: 3414, 1: 21, 2: 1635, 3: 6} -> 3315 fires
viirs-snpp 23349 detections {0: 17533, 1: 633, 2: 4277, 3: 906} -> 14880 fires
```

The CSVs are now in `~/.cache/firms-client/`: run it again and nothing is
downloaded. The country is its English name, as FIRMS writes it (`Italy`,
`Greece`, `United_States`…).

### 3. Or the last days, with a MAP_KEY

The archive runs up to the previous year. For the last days, get a free
[MAP_KEY](https://firms.modaps.eosdis.nasa.gov/api/map_key/) (an e-mail
address is enough) and ask the area API:

```python
from firms_client import fetch_area, select

ITALY = (6.0, 36.0, 19.0, 47.6)  # west, south, east, north

rows = await fetch_area(client, MAP_KEY, "VIIRS_NOAA20_NRT", ITALY, days=3)
fires = select(rows, min_frp_mw=1.0)
```

`days` goes from 1 to 5 (the API's limit). Without a date it is the last
`days` days up to today; `on_date=date(2026, 8, 1)` asks for the `days` days
**starting** on that date. FIRMS counts **two transactions for each day**
asked, whatever the size of the box: a 5-day request costs 10 of the
5,000 a key has every 10 minutes. For a longer range, `fetch_area_range`
splits it into 5-day requests (31 days: 7 requests, 62 transactions):

```python
from datetime import date

from limen_common.http import RetryPolicy

from firms_client import fetch_area_range

july = await fetch_area_range(
    client,
    MAP_KEY,
    "VIIRS_SNPP_SP",
    ITALY,
    date(2025, 7, 1),
    date(2025, 7, 31),
    retry=RetryPolicy(),  # 429, 5xx and dropped connections, with backoff
)
```

The retry policy is the one every Limen library shares,
[`limen_common.http.RetryPolicy`](https://github.com/agent-engineering-studio/limen-common):
429, 500, 502, 503 and 504 and transport errors are tried again, 3 times by
default, the wait doubling from 1 s up to 30 s, a `Retry-After` honoured.
`firms_client.RetryPolicy` is the same class under its 0.12 name; it still
takes `attempts=` and `transport_errors=`, warns, and goes in 0.14.

The MAP_KEY sits in the URL of the area API. It never leaves in a message:
the errors of `fetch_area`, `map_key_status` and `data_availability` carry
`***` in its place (their text and their request's URL), the `httpx` logger
gets a filter that does the same to its request lines, and `redact(text)`
does it to any text of yours (`firms_client.redaction` for the rest).

The area API is never cached. Its near-real-time (`*_NRT`) rows carry **no
`type`**, so `select()` cannot drop industrial sources from them: see
[a static-source mask](#near-real-time-data-without-the-steelworks). The
standard-processing (`*_SP`) sources, months behind, do carry `type`, as the
archives do.

VIIRS S-NPP has no near-real-time data after 2 November 2026
(`data_availability()` on 3 December 2026), while NOAA-20, NOAA-21 and
MODIS run up to today: the command line, `area_digest` and the demo page
use `VIIRS_NOAA20_NRT` by default.

### 4. Or from a shell

```bash
firms archive Italy 2025                      # a summary, by type
firms archive Italy 2025 --fires --format geojson > fires.geojson
firms archive Greece 2024 --product modis --format csv
FIRMS_MAP_KEY=… firms area --bbox 6,36,19,47.6 --days 3 --fires
FIRMS_MAP_KEY=… firms area --bbox 6,36,19,47.6 --source VIIRS_SNPP_SP --from 2025-07-01 --to 2025-07-31
FIRMS_MAP_KEY=… firms area --bbox 6,36,19,47.6 --days 2 --mask Italy --fires   # without Italy's steelworks
firms anomaly Italy 2017 --month 7
```

```
23349 detections
  vegetation fire: 17533
  active volcano: 633
  static land source: 4277
  offshore: 906
from 2025-01-01 to 2025-12-31, busiest day 2025-07-22
FRP: max 420.84 MW, total 148141 MW
```

The command line retries on 429, 5xx and dropped connections.

### 5. Answers for an assistant

The library has no tool server of its own: `firms_client.answers` holds what
an assistant needs, as plain async functions that return JSON-ready dicts of
a few kilobytes, never raw rows, so the numbers an agent quotes are computed
here. Whoever builds an assistant or a tool server (MCP or any other) turns
each one into a tool with one call, under the same name, and gives the model
`ANSWER_RULES` as its instructions:

```python
from firms_client import ANSWER_RULES, answer_client, failure_message, fire_history

async with answer_client() as client:  # httpx.AsyncClient, 120 s timeout
    try:
        await fire_history(client, "Italy", bbox=[12.4, 37.5, 15.7, 38.4], today=date.today())
    except Exception as error:
        message = failure_message(error)  # FirmsError, ValueError: for the asker
        if message is None:
            raise  # anything else is a bug
```

| Function | Answers |
|---|---|
| `fire_history(client, country, *, product, first_year, last_year, bbox, today)` | detections and fires per year, from the open archives |
| `archive_digest(client, country, year, *, product, bbox, top_events)` | one year: by type and month, largest events, hottest cells |
| `area_digest(client, bbox, *, map_key, source, days \| start+end, top_events, mask_country, land_cover)` | the area API, last days or any range; with `mask_country`, without static sources |
| `season_digest(client, country, year, *, month, product, bbox, first_year)` | was this year or month unusual? rank, percentile, robust z (a tool server's `season_anomaly`) |
| `export_geojson(client, country, year, filename, *, product, bbox, fires_only, directory)` | a GeoJSON file in `export_directory()`: `FIRMS_EXPORT_DIR`, default `exports/` in the data directory |
| `fires_in_area(client, country, year, bbox, *, start, end, product, land_cover, top_events)` | facts: detections, fires, fire-days, the largest events and what burnt under them |
| `event_facts(client, country, year, bbox, *, start, end, product, land_cover, places)` | facts for a bulletin about the largest event, with your places |
| `trust_at(client, latitude, longitude, *, mask_country, land_cover, today)` | facts: how far a detection here reads as a vegetation fire, and the land around |
| `detection_odds(area_ha, *, period)` | facts: how often FIRMS saw an Italian fire of that size |
| `check_answer(text, answer_facts, *, lang, question)` | the numbers of a text the facts do not give |

Around them: `ANSWER_RULES` (the traps: type, presence-only, no `type` in
near-real-time data, not measured is not 0, and the NASA acknowledgement),
`answer_client(transport=None)`, `require_map_key()` (the MAP_KEY from
`FIRMS_MAP_KEY`, read on the server: the model never sees it; `area_digest`
calls it when no `map_key` is passed), `parse_bbox(values)` and
`failure_message(error)`. Bad arguments raise `ValueError`, failures of FIRMS
`FirmsError`, both with a message meant for the asker. The functions that read
land cover need `firms-client[landcover]`.

---

## The page of a Comune, with Docker

For a Comune that wants the fires on its own site, with nothing to install
but Docker:

```bash
cp .env.example .env     # the Comune: FIRMS_UI_LAT, FIRMS_UI_LON, FIRMS_UI_PLACE
docker compose up -d     # the page: http://127.0.0.1:3005
```

The page reads one area around the Comune (`FIRMS_UI_RADIUS_KM`, 10 km by
default) and shows, in Italian or English, with Bootstrap Italia:

- the fires of the **last 7 days**, from the area API, when `.env` has a
  `FIRMS_MAP_KEY`. Without a key the page shows the yearly archives only,
  and says so: the last days are *not measured*, not zero;
- the fires of **each archive year** in the area, the largest of them and
  what land burnt (ESA WorldCover), and a bar per year;
- **how far to trust** a detection at any point clicked (`facts.place`);
- «Non è un'allerta» / «Not an alert» always in view, the presence-only
  note, and the NASA and ESA credits.

<p align="center">
  <img src="https://raw.githubusercontent.com/agent-engineering-studio/firms-client/main/docs/images/ui-comune-en.jpg" alt="The page set on Palermo, 2023 season: the fire of 25-26 July with 84 detections on natural land, a bar per year, and trust 1 at a clicked point" width="100%">
</p>

At startup the API downloads the archives of the country (Italy: about 2 MB a
year) and the WorldCover tiles of the area (about 60 MB each), once, into the
volume `firms-data`. The ports listen on 127.0.0.1 only: publish the page
through a proxy with HTTPS. `FIRMS_UI_FRAME_ANCESTORS` lets the Comune's site
show it in an iframe (`?embed=1` drops the header). Every answer of the API
(`demo/api.py`, `/api/health`, `/api/season`, `/api/recent`, `/api/history`,
`/api/trust`) is a `facts` answer.

The MAP_KEY comes from `.env` or from a file in `./secrets` mounted
read-only (`FIRMS_MAP_KEY_NAME`); it is never copied into an image, and
never written to a log or an answer (a test checks both).

Two more, on request:

```bash
docker compose --profile notebook up -d   # JupyterLab on the notebooks: http://127.0.0.1:8883
docker compose run --rm cli --help        # the command line
```

`make up`, `make demo`, `make docker`, `make down` and `make logs` do the
same; `make init` installs every extra and downloads the Italian archives
without Docker, and `make help` lists every target. The
notebooks are in [`notebooks/`](notebooks/README.md): a national fire
history, one season against the others, how much to trust a detection, and
per-cell features for a model. Installing it for a Comune, licences
included: [`docs/riuso.md`](docs/riuso.md).

---

## Where downloads are saved

Everything the library downloads goes to **one data directory**, and is
read from there: the yearly archives, the static mask, the WorldCover copy,
`sync.json`. Pass `directory=` to a function to choose another; otherwise:

1. `$FIRMS_CLIENT_DATA_DIR`: this library's folder alone, under the name
   every Limen library reads for its own (`limen_common.data_dir`);
   `FIRMS_DATA_DIR`, the name before 0.13, still works, after it;
2. `$DATA_ROOT/firms-client`: `DATA_ROOT` is the data root the
   agent-engineering-studio libraries share, each in its own folder
   (`/data/firms-client`, `/data/egms-client`, …);
3. else `~/.cache/firms-client` (or `$XDG_CACHE_HOME/firms-client`).

Each is read from the environment, else from a `.env` file in the current
directory. The MAP_KEY works the same way (`FIRMS_MAP_KEY`, environment
or `.env`). `.env.example` lists every setting:

```bash
cp .env.example .env   # then set DATA_ROOT and FIRMS_MAP_KEY
```

```
~/.cache/firms-client/
├── modis_2025_Italy.csv          400 KB
├── viirs-snpp_2025_Italy.csv     1.8 MB
└── viirs-snpp_2024_Italy.csv     …
```

```mermaid
flowchart TD
    Q["fetch_archive(client, VIIRS_SNPP, 2025, 'Italy')"] --> E{"viirs-snpp_2025_Italy.csv<br/>in the data directory?"}
    E -->|yes| R["read from disk<br/>no request"]
    E -->|no| G["GET the yearly CSV"]
    G -->|404| N["None<br/>(not cached: it may be published later)"]
    G -->|200| P["stream to …csv.part"]
    P --> V{"is it a hotspot CSV?"}
    V -->|no| X["delete .part<br/>raise FirmsError"]
    V -->|yes| M["rename to .csv"] --> R
```

A file that exists is whole: downloads are streamed to a `.part` file and
renamed only when complete. To refresh a year, delete its file.

In **Docker**, point it at a volume so the data survives the container:

```yaml
services:
  app:
    environment:
      DATA_ROOT: /data
    volumes:
      - ${DATA_ROOT:-./data}:/data
```

The other agent-engineering-studio libraries read the same `DATA_ROOT`, so
one volume holds all of them, each in its own folder.

### Download it all once: `firms init`

For a server or an installer: the yearly archives and the **whole**
WorldCover tiles over a box, in one idempotent, resumable step, with no
`rasterio` needed:

```bash
firms init Italy --bbox 6,35,19,48               # VIIRS 2012-last year + 23 tiles, 1.3 GB
firms init Italy --years 2016-2025 --product all # MODIS too, no tiles
```

A file already there is skipped; a download goes to `.part` and is renamed
when complete; a failed file is reported (exit code 1) and the rest goes
on, so running it again resumes. In Python, with your own client and your
own retry (the library retries nothing unless given `retry=RetryPolicy()`):

```python
report = await init(country="Italy", years=range(2012, 2026), bbox=(6, 35, 19, 48), client=client)
report.downloaded, report.skipped, report.missing, report.failed, report.ok
```

`missing` lists the years not published and the tiles of open sea (they do
not exist); they are not errors. `download_archive` and
`download_worldcover_tile` do one file each, for an application that
retries file by file. The static mask is built later from the archives,
offline.

### Fill it before you need it: `firms sync`

The library reads lazily: an archive the first time it is asked for, the
static mask the first time it is needed (built from every year, about
30 MB for Italy), WorldCover a block at a time from ESA's bucket. Fine for
a script. A server, or a machine that should not reach NASA and ESA while
it answers, does it all once, before it starts:

```bash
firms sync Italy                                  # archives 2012-last year + static mask
firms sync Italy --worldcover 16.4,40.5,16.8,40.8 # + WorldCover over a Comune, for trust()
firms sync Italy --product all                    # MODIS archives too
```

It does exactly what the lazy path would, in advance, into the same data
directory, and writes `sync.json` (what is there, and when). Running it
again costs nothing: archives on disk are kept, the mask is read back, a
WorldCover copy that already covers the box is left alone (on Italy: 8 s
the first time with the archives cached, 0.5 s the second). In Python:
`await sync(client, "Italy", worldcover=bbox, now=datetime.now(UTC))` (the library
never reads the clock: `now` sets the last archive year and the `synced`
of `sync.json`). `WorldCover.synced()` reads
the local copy, and falls back to the bucket where there is none.

The current year is not in the archives, and the area API is never
cached: those are the live part, and need the network and a MAP_KEY.

---

## Not every hotspot is a fire

A satellite sees **heat**, not fire. Steelworks, refineries, gas flares,
volcanoes and offshore platforms are hot every day of the year, and they
come through at **high confidence**, because they really are hot. FIRMS
labels every detection with a `type`:

| `type` | Constant | Meaning |
|:---:|---|---|
| `0` | `VEGETATION_FIRE` | presumed vegetation fire |
| `1` | `ACTIVE_VOLCANO` | active volcano |
| `2` | `STATIC_LAND_SOURCE` | other static land source: industry, gas flares |
| `3` | `OFFSHORE` | offshore |

<p align="center">
  <img src="https://raw.githubusercontent.com/agent-engineering-studio/firms-client/main/docs/images/map.svg" alt="Map of Italy with 2025 VIIRS detections coloured by type: vegetation fires across the south and the islands, industrial sources in the Po valley and Taranto" width="100%">
</p>

On Italy, about **a quarter** of the VIIRS detections are not vegetation
fires, and 98% of those pass a nominal-confidence filter. Without
`type == 0`, the most "burnt" square kilometre in the country over the
whole archive is the ILVA steelworks in Taranto, with **3,308 fire-days**.

<p align="center">
  <img src="https://raw.githubusercontent.com/agent-engineering-studio/firms-client/main/docs/images/types.svg" alt="Share of detection types over Italy in 2025: MODIS 67% vegetation, 32% industry; VIIRS S-NPP 75% vegetation, 18% industry, 4% offshore, 3% volcano" width="100%">
</p>

| Italy, 2025 | Detections | Vegetation (0) | Volcano (1) | Industry (2) | Offshore (3) | `select()` keeps |
|---|---:|---:|---:|---:|---:|---:|
| MODIS | 5,076 | 3,414 | 21 | 1,635 | 6 | 3,315 |
| VIIRS S-NPP | 23,349 | 17,533 | 633 | 4,277 | 906 | 14,805 |

The difference is starkest in winter, when there are few real fires and
the factories keep burning:

<p align="center">
  <img src="https://raw.githubusercontent.com/agent-engineering-studio/firms-client/main/docs/images/monthly.svg" alt="Monthly VIIRS detections over Italy in 2025, stacked: vegetation fires peak in July (4,859); the other types stay between 255 and 875 a month" width="100%">
</p>

<details>
<summary>The numbers behind the chart</summary>

| VIIRS S-NPP, Italy 2025 | Jan | Feb | Mar | Apr | May | Jun | Jul | Aug | Sep | Oct | Nov | Dec |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Vegetation fire | 76 | 117 | 357 | 322 | 590 | 3,018 | 4,859 | 4,214 | 2,751 | 1,034 | 118 | 77 |
| Everything else | 263 | 292 | 411 | 538 | 509 | 875 | 648 | 609 | 628 | 422 | 366 | 255 |

</details>

Two things no filter fixes: **crop-residue burning** is a real vegetation
fire (`type` 0), and only land cover can set it apart; and FIRMS is
**presence-only**, so no detection does not mean nothing burnt (clouds,
smoke and the time of the overpass all hide fires).

All the images above are drawn from the real archives by
[`docs/make_images.py`](./docs/make_images.py), with this library.

---

## How it works

### Two doors in: archives and area API

<p align="center">
  <img src="https://raw.githubusercontent.com/agent-engineering-studio/firms-client/main/docs/images/coverage.svg" alt="Timeline: MODIS archive from 2000 and VIIRS S-NPP from 2012, both open with no key; VIIRS NOAA-20 and NOAA-21 only through the near-real-time area API with a MAP_KEY" width="100%">
</p>

| | Per-country archive | Area API |
|---|---|---|
| Function | `fetch_archive`, `download_archive` | `fetch_area` |
| What | one country, one whole year | any bounding box, 1-5 days per query |
| Products | `MODIS` (2000-), `VIIRS_SNPP` (2012-) | `VIIRS_SNPP_NRT`, `VIIRS_NOAA20_NRT`, `VIIRS_NOAA21_NRT`, `MODIS_NRT` (`NRT_SOURCES`) |
| Key | none | free MAP_KEY |
| Latency | up to the previous year | about 3 hours |
| Processing | standard (SP), with `type` | near-real-time |
| Cached on disk | yes | no |
| URL | `…/data/country/{product}/{year}/{product}_{year}_{country}.csv` | `…/api/area/csv/{key}/{source}/{w,s,e,n}/{days}[/{date}]` |

### From a CSV row to a `Hotspot`

MODIS and VIIRS share one layout, with two differences the parser absorbs:
confidence (a percentage for MODIS, a level for VIIRS) and the 4 µm
brightness column (`brightness` vs `bright_ti4`). Every row becomes a frozen
dataclass:

| Field | Type | Example | Notes |
|---|---|---|---|
| `latitude`, `longitude` | `float` | `40.52`, `17.21` | degrees, WGS84 |
| `acq_date` | `date` | `2025-07-24` | UTC; `acq_date_local` is the day in Rome |
| `acq_time` | `int` | `126` | UTC `HHMM`: `126` is 01:26 |
| `confidence` | `str \| None` | `"n"`, `"high"`, `"87"` | as written; see `confidence_level` |
| `frp_mw` | `float \| None` | `12.4` | fire radiative power, MW |
| `brightness_k` | `float \| None` | `331.2` | 4 µm brightness temperature, K |
| `daynight` | `str \| None` | `"D"` | day or night overpass |
| `satellite`, `instrument` | `str \| None` | `"N"`, `"VIIRS"` | |
| `detection_type` | `int \| None` | `0` | the FIRMS `type`; `is_vegetation_fire` reads it |
| `brightness_t5_k` | `float \| None` | `274.9` | 11 µm brightness, K (`bright_ti5` / `bright_t31`) |
| `scan_km`, `track_km` | `float \| None` | `0.4`, `0.37` | pixel size along scan and track |
| `version` | `str \| None` | `"2"`, `"2.0NRT"` | collection and processing |

Rows without coordinates, date or a valid time are skipped.

### What `select()` keeps

```mermaid
flowchart TD
    H["Hotspot"] --> T{"vegetation_only and<br/>type is 1, 2 or 3?"}
    T -->|yes| D1["❌ dropped<br/>volcano · industry · offshore"]
    T -->|"no (type 0, or no type)"| V{"vegetation_only and within<br/>volcano_km of an active volcano?"}
    V -->|yes| D4["❌ dropped<br/>volcanic"]
    V -->|no| C{"confidence"}
    C -->|missing| F
    C -->|"VIIRS level"| L{"≥ min_confidence?<br/>(nominal)"}
    C -->|"MODIS %"| P{"≥ min_confidence_pct?<br/>else mapped: &lt;30 low,<br/>30-79 nominal, 80+ high"}
    L -->|no| D2["❌ dropped"]
    P -->|no| D2
    L -->|yes| F{"min_frp_mw > 0?"}
    P -->|yes| F
    F -->|"no"| K["✅ kept"]
    F -->|"yes: FRP ≥ min"| K
    F -->|"yes: FRP lower or missing"| D3["❌ dropped"]
```

`select(rows, vegetation_only=True, min_confidence="nominal",
min_confidence_pct=None, min_frp_mw=0.0, volcano_km=8.0)`:

- a row **without `type`** is kept, since it cannot be judged;
- a row within **8 km of the summit of an active volcano** is dropped,
  whatever its `type`: FIRMS types part of a lava flow `0` (Etna, February
  2025: 41 of 94 detections). The volcanoes are those with an eruption
  since 2012 in the Smithsonian Global Volcanism Program's *Volcanoes of the
  World* (174; in Italy Etna and Stromboli, not Vesuvius), and
  `near_volcano(lat, lon)` says which. Within 8 km of Etna's summit 33 % of
  the `type` 0 detections of 2012-2025 fall in June-September, against 80 %
  for Italy: they burn all year, as lava does. Beyond 10 km it is 75-92 %,
  and those fires are kept. `volcano_km=None` keeps everything;
- a **missing confidence** is kept: losing a real fire is worse than keeping
  a doubtful pixel;
- `confidence_level("87")` → `"high"`, `confidence_level("n")` → `"nominal"`:
  use it to put both instruments on one scale yourself.

### What happens on errors

| FIRMS answers | You get |
|---|---|
| archive year not published (404 with a JSON body) | `None` |
| an error page with HTTP 200 instead of a CSV | `FirmsError` |
| bad MAP_KEY or source (HTTP 400, plain text `Invalid MAP_KEY.`) | `FirmsError` |
| area API, nothing detected (empty body) | `[]` |
| 5xx, timeouts, network errors | `httpx` exceptions (the MAP_KEY replaced by `***`), unless you pass `retry=RetryPolicy()` |

---

## Recipes

### The fire history of a country

```python
from firms_client import VIIRS_SNPP, archive_years, fetch_archive, select


async def history(client: httpx.AsyncClient, country: str) -> dict[int, int]:
    """Vegetation fires per year; the first run downloads, the next ones read from disk."""
    per_year = {}
    for year in archive_years(VIIRS_SNPP, until=2025):
        rows = await fetch_archive(client, VIIRS_SNPP, year, country)
        if rows is not None:
            per_year[year] = len(select(rows))
    return per_year
```

### Fire-days per square kilometre

`cell_stats` counts the distinct days with a vegetation fire in each cell of
a grid. `LaeaGrid()` is the 1 km EEA reference grid (ETRS89-LAEA, EPSG:3035),
computed with no extra dependency; any object with `cell_of`, `area_km2` and
`centre` will do, so a model's own grid works too:

```python
from firms_client import LaeaGrid, cell_stats, select

rows = []
for year in range(2016, 2026):
    rows += await fetch_archive(client, VIIRS_SNPP, year, "Italy") or []
mask = await fetch_static_mask(client, "Italy", today=date.today())
grid = LaeaGrid()

with WorldCover.synced() as land:  # firms sync Italy --worldcover … first
    stats = cell_stats(select(rows, vegetation_only=False), grid, mask=mask, land=land)

for cell, s in sorted(stats.items(), key=lambda kv: -(kv[1].fire_days or 0))[:5]:
    print(grid.code(cell), s.fire_days, "fire-days,", f"cropland {s.cropland:.0%}")
```

Each `CellStats` has `fire_days`, `fire_days_per_km2`, `cropland` and
`natural` (the WorldCover share under the fire-days, 0 to 1), `static_km`
(the distance to the nearest static source of the mask) and `score` (`trust`
at the centre). **`None` is not measured, never 0**: a cell on a static
source of the mask is not measured, and with no land cover or no fire-day
`cropland` is `None`. Pass `cells=` with the whole grid to get the zeros.
Rows with no `type` (the area API) are skipped unless `include_untyped=True`:
label them with the mask first. Without `select()` and without the `type`
filter, the top of the list would be your country's steelworks.

From a shell: `firms cells Italy 2024 2025 --mask --land > cells.csv`.

### A training set for a fire-risk model

`build_training_set` gives one row per grid cell per day: `cell_id`, `lat`,
`lon`, `date`, `fire` (1 or 0), `detections`, `frp_mw_sum`, `observed`, and
the `classify_burning` kind of the fire when a land cover is given. It
builds the table and trains nothing.

```python
from datetime import date
from firms_client import (
    LaeaGrid,
    build_training_set,
    footprint,
    missing_days,
    select,
    write_training_csv,
)

rows = []
for year in range(2012, 2026):
    rows += await fetch_archive(client, VIIRS_SNPP, year, "Italy") or []
grid = LaeaGrid(size_m=10_000)  # 10 km cells of the EEA grid: 10kmE455N138
table = build_training_set(
    select(rows, vegetation_only=False),
    grid=grid,
    start=date(2012, 1, 1),
    end=date(2025, 12, 31),
    cells=footprint(rows, grid),  # or bbox=(w, s, e, n)
    mask=await fetch_static_mask(client, "Italy"),  # steelworks and flares out
    missing=await missing_days(client),  # the days FIRMS has no data
)
with open("train.csv", "w", newline="") as out:
    balance = write_training_csv(table, out)  # streamed: no pandas needed
print(balance.describe())
```

**The presence-only trap.** FIRMS lists the fires it saw, never the places
it looked at. A day with no data is not a day with no fire, so a cell-day is
`observed` only when the day is in the product's record (VIIRS S-NPP from 20
January 2012), FIRMS's missing-data table does not list it, and the
satellite passes over that latitude every day (VIIRS everywhere, MODIS from
32.2°). Otherwise `observed` is `False` and `fire`, `detections` and
`frp_mw_sum` are empty, never 0. **Clouds are not known**: FIRMS publishes no
cloud mask, so an observed day under cloud reads as `fire = 0`; and small
fires are often missed (`seen()`). Treat `0` as "no fire FIRMS could
detect".

Italy, 2012-2025, 10 km cells (`docs/training_set_italy.py`, 3.5 minutes on
a laptop): 2,932 cells (the archive's footprint) × 5,114 days = 14,994,248
rows, 151 MB gzipped. Fire 106,420 (0.71 %), no fire 14,729,500 (98.2 %),
not observed 158,328 (1.06 %: 19 days before the first VIIRS day and 35
days with no S-NPP data). No detection of the archive falls on a day the
missing-data table lists.

From a shell: `firms training-set Italy 2012 2025 --size-km 10 --mask --out train.csv`.

**Joining weather and vegetation is yours.** The table has the cell centre
and the day, which is all a join needs. A recipe with pandas and xarray
(not dependencies of this library):

```python
import pandas as pd
import xarray as xr

train = pd.read_csv("train.csv", parse_dates=["date"])
train = train[train.observed]  # or keep them, and model the missing days

# ERA5 daily (Copernicus CDS: 2 m temperature, precipitation, wind, ...),
# nearest grid point to each cell centre, same day.
era5 = xr.open_dataset("era5_daily_italy.nc")
at = era5.sel(
    latitude=xr.DataArray(train.lat.to_numpy(), dims="row"),
    longitude=xr.DataArray(train.lon.to_numpy(), dims="row"),
    time=xr.DataArray(train.date.to_numpy(), dims="row"),
    method="nearest",
)
train = train.assign(**{name: at[name].to_numpy() for name in ("t2m", "tp")})

# NDVI (MODIS MOD13A2, 16-day composites): your mean per cell_id, then the
# last composite *before* the day; one after it sees the burn scar.
ndvi = pd.read_csv("ndvi_cells.csv", parse_dates=["date"])  # cell_id, date, ndvi
train = pd.merge_asof(
    train.sort_values("date"),
    ndvi.sort_values("date"),
    on="date",
    by="cell_id",
    direction="backward",
)
```

Split by year, not at random: neighbouring days of one fire are not
independent samples.

### A monthly chart

With `pip install matplotlib`:

```python
import matplotlib.pyplot as plt

rows = await fetch_archive(client, VIIRS_SNPP, 2025, "Italy")
fires = [0] * 12
other = [0] * 12
for r in rows:
    (fires if r.is_vegetation_fire is not False else other)[r.acq_date.month - 1] += 1

months = range(1, 13)
plt.bar(months, other, label="industry, volcano, offshore")
plt.bar(months, fires, bottom=other, label="vegetation fire")
plt.legend()
plt.title("VIIRS detections over Italy, 2025")
plt.show()
```

### GeoJSON for QGIS or a web map

```python
import json

from firms_client import to_csv, to_geojson

Path("fires.geojson").write_text(json.dumps(to_geojson(select(rows))))
Path("fires.csv").write_text(to_csv(select(rows)))  # every field, one row per hotspot
```

### Fire events, not pixels

One fire is often dozens of hotspots, seen by several satellites over
several days. `cluster` links hotspots within `radius_m` and `gap_days` of
each other into `FireEvent`s, the largest by total FRP first:

```python
from firms_client import cluster

events = cluster(select(rows), radius_m=750, gap_days=1)  # VIIRS; ~2000 m for MODIS
for e in events[:3]:
    print(e.start, e.days, "days", e.size, "hotspots", f"{e.total_frp_mw:.0f} MW", e.bbox)
```

On Italy in 2025 the 14,805 VIIRS fires make 8,228 events.

### A digest for people and LLMs

`summarize` does the counting and returns a JSON-ready dict of a few
kilobytes: counts by type, month and day/night, the fires `select()` keeps,
the largest events, the cells hot on the most days, the caveats and the
NASA attribution. Put it in a prompt instead of 23,000 rows: every number
in it comes from code.

```python
from firms_client import summarize

digest = summarize(rows, top_events=10, top_cells=5)
digest["hot_cells"][0]
# {'latitude': 45.15, 'longitude': 9.94, 'fire_days': 212, 'detections': 430,
#  'not_vegetation_share': 0.991}
```

From a shell: `firms archive Italy 2025 --format json`.

### Near-real-time data without the steelworks

Area API rows have no `type`, so `select()` keeps every steelworks and
volcano. A **static-source mask** learns from a country's archives where
they are, cell by cell (0.01°), and gives live rows the `type` of the place
they fall in:

```python
from firms_client import fetch_static_mask

mask = await fetch_static_mask(client, "Italy", today=date.today())  # 2012-last year, cached
live = await fetch_area(client, MAP_KEY, "VIIRS_NOAA21_NRT", ITALY, days=1)
fires = select(mask.label(live))  # industry, volcanoes and platforms drop out
```

A cell is static when most of its archive detections are FIRMS `type`
1-3 (`labelled`), or when it burned on at least 30 days, in 6 years and
in 8 different months (`persistent`: a source FIRMS calls vegetation).
`mask.verdict(h)` says which, with the history behind it, and
`label(..., spare_frp_mw=50)` keeps strong detections untouched.

How well does it work? The mask was learned on Italy 2012-2024, then the
2025 archive was stripped of its `type`, as live data are, and labelled
([`docs/evaluate_mask.py`](./docs/evaluate_mask.py)):

| Italy 2025, `type` hidden | |
|---|---:|
| static detections (FIRMS type 1-3) caught | **99.3%** (5,775 / 5,816) |
| of those, with the right type | 97.1% |
| precision | 91.2% (91.6% on the learnt cells) |
| FIRMS type 0 masked | 3.2% (556 / 17,533) |
| `select()` without the mask | 19,440 fires, 4,635 of them static |
| `select()` with the mask | 14,402 fires, **40** of them static |

Part of the "type 0 masked" are not mistakes: the Etna lava flow of
February 2025, and type-0 detections inside the Taranto steelworks. 29
rows are labelled by the volcanic rule, which is not learnt (`volcanic`:
within 8 km of an active volcano, when the cell itself is not static): 26
of them FIRMS types 0, all on Etna (13 in February, 4 in April, 9 in
August). On the cells the mask learnt, precision is 91.6%, as before the
rule.

### A new flare, or a country with no history

The mask knows only places the archives saw. For a new source, or a country
whose archives you have not downloaded, `static_model()` gives each
detection a **probability** of being a static source, from what the
satellite measured (FRP, the I4 brightness and the I4 - I5 difference,
day/night, pixel size) and from what is known around it (the fire-days of
its 0.01° cell and of the cells around it so far, the distance to the
nearest static cell of a mask, if you have one). No position: it does not
know where the Italian steelworks are.

```python
from firms_client import static_model

model = static_model()  # gradient-boosted trees, shipped as JSON, pure Python
p = model.probabilities(live, history=past_rows, mask=mask)  # None for MODIS rows
fires = select(model.label(live, history=past_rows, mask=mask))  # type 2 from p >= 0.5
```

`history` is the rows before the ones scored (archive years, the live rows
of the days before; typed or not), and fire-days count only days before a
row's own. `mask` is optional. `label(..., threshold=0.8)` is stricter,
`spare_frp_mw` works as for the mask.

How well does it work? Trained on Italy and Spain (2013-2022, FIRMS
`type` 2-3 against `type` 0; volcanoes, `type` 1, left out), tested on
**Greece and Portugal, 2024 and 2025**: countries and years it never saw.
N is the years of archive before the test year given to both the mask
(built from them) and the model. 34,590 labelled detections, 1,610 of them
static ([`tools/train_static_model.py`](./tools/train_static_model.py),
model card: [`static_model.md`](./src/firms_client/data/static_model.md)):

| N years of history | method | static precision | static recall | vegetation precision | vegetation recall |
|---|---|---:|---:|---:|---:|
| 0 | mask | - | 0.0% | 95.3% | 100.0% |
| 0 | **model** | **88.1%** | **86.6%** | 99.4% | 99.4% |
| 1 | mask | 90.1% | 96.2% | 99.8% | 99.5% |
| 1 | model | 91.3% | 95.0% | 99.8% | 99.6% |
| 3 | mask | 90.3% | 94.2% | 99.7% | 99.5% |
| 3 | model | 91.1% | 95.2% | 99.8% | 99.6% |
| all (12-13) | mask | 84.5% | 97.3% | 99.9% | 99.1% |
| all (12-13) | model | 84.6% | 97.8% | 99.9% | 99.1% |

It beats the mask **only with less than one year of history** (N = 0):
there the mask has nothing and the model finds 87% of the static
detections, from the current year's fire-days and the pixel alone. With one
year or more it matches the mask: static F1 0.931 against 0.930 at N = 1,
0.907 against 0.904 with every year, never lower pooled over the two
countries at N = 0, 1, 2, 3, 5, 8, all. Country by country it loses a
little at times (Portugal 2024, N = 1: recall 95.6% against 97.6%). Of the
static detections the mask misses with every year of history, it finds 11
of 44, at the cost of 17 vegetation detections. Precision stays near 85-91%
for both: part of FIRMS's own `type` 0 falls inside static cells.

The same test on other countries, with the same rules (learnt on 2012-2024,
2025 with its `type` hidden; `uv run python docs/evaluate_mask.py <Country> 2025`):

| 2025, `type` hidden | static caught | precision | type 0 masked | of them at FIRMS sites | static left by `select()` | mask built in | mask file |
|---|---:|---:|---:|---:|---:|---:|---:|
| Italy | 99.3% | 91.2% | 3.2% (556 / 17,533) | 78% | 40 of 4,635 | 0.6 s | 0.3 MB |
| Greece | 96.6% | 84.7% | 2.4% (91 / 3,759) | 75% | 18 of 521 | 0.2 s | 0.1 MB |
| Spain | 99.4% | 86.8% | 1.8% (499 / 27,444) | 85% | 21 of 3,234 | 0.7 s | 0.2 MB |
| Portugal | 99.3% | 86.2% | 0.3% (43 / 13,330) | 98% | 2 of 270 | 0.2 s | 0.1 MB |
| France | 99.7% | 91.0% | 12.3% (540 / 4,403) | 82% | 16 of 5,358 | 0.4 s | 0.1 MB |
| Turkey | 97.5% | 92.7% | 3.6% (972 / 26,722) | 84% | 310 of 12,406 | 1.5 s | 0.5 MB |
| United_States | 96.5% | 89.0% | 3.0% (11,197 / 376,029) | 76% | 3,236 of 81,792 | 14 s | 7.7 MB |

"At FIRMS sites": in a cell where FIRMS itself types other detections
1-3, in the archives or in 2025, so a refinery or a steelworks whose
detections FIRMS types now 0, now 2. "Mask built in" is
`build_static_mask` on rows already read, on a machine shared with other
jobs; reading the archives costs more: 2-14 s for the European countries,
102 s for the United States, whose 13 archives are 570 MB and 6.7 million
rows (136 s in all, 406 s with the first download, and a peak of 4.7 GB of
memory).

With the volcanic rule (not learnt, within 8 km of an active volcano) the
rows of Italy, Spain (3 rows, on the Canaries) and the United States (701
rows, 615 of them type 0) change; precision on the learnt cells alone is
unchanged: 91.6 %, 86.9 % and 89.5 %. Greece, Portugal, France and Turkey
have no row within the radius in 2025.

Where the defaults look worse, the reason is not the rules:

- **France, 12.3 % type 0 masked**: France has few vegetation fires
  (4,403 type-0 detections in 2025, against 17,533 in Italy), so the same
  number of mistakes weighs four times as much. In absolute terms they are
  as many as in Italy (540 and 530), and they sit on industrial sites the
  mask knows (82 % at places FIRMS types 1-3 at other times; by
  OpenStreetMap, the largest are the refineries and chemical plants of
  Dunkirk, Lavéra, Gonfreville by Le Havre, Feyzin and Donges), where
  FIRMS types the same place now 0, now 2.
- **Turkey, 310 static detections left**: most of them are sources younger
  than the `persistent` rule allows (6 years). The two largest, near Soma
  (39.12, 27.53) and Aliağa (38.76, 26.94), burnt from 2023 and 2024 and
  FIRMS typed them 0 until 2025; the mask has nothing to learn them from.
  `MaskRules(persistent_years=4)` catches 98.7 % instead of 97.5 % (it
  misses 169 static detections instead of 318), masking 3.9 % of type 0
  instead of 3.6 %; in Italy and France it changes nothing. Measured on 2025 alone,
  so it is an option, not a new default:
  `fetch_static_mask(client, "Turkey", rules=MaskRules(persistent_years=4))`.

### Is this season unusual?

`season_anomaly` puts a year, or a month of it, against every other
archive year: rank, percentile and a robust z-score (median and MAD).

```python
from firms_client import season_anomaly

a = await season_anomaly(client, "Italy", 2017, month=7, today=date.today())
a.describe()  # '2017: 7,552, the highest of 14 years (robust z +3.8)'
```

From a shell: `firms anomaly Italy 2017 --month 7`, or
`firms anomaly Italy 2021 --bbox 12.3,36.6,15.7,38.35` for Sicily.

### Crop burning or wildfire?

`type` 0 says *vegetation*, not which: stubble burnt after the harvest and
a forest fire look the same to the satellite. The land cover under an
event tells them apart. With `pip install 'firms-client[landcover]'`,
`WorldCover` reads [ESA WorldCover](https://esa-worldcover.org/) 10 m
(open data, no account) straight from its public bucket, fetching only the
blocks under the hotspots:

```python
from firms_client import WorldCover, classify_burning, cluster

with WorldCover() as land:
    for event in cluster(select(rows))[:20]:
        verdict = classify_burning(event, land)
        print(event.start, verdict.kind, verdict.reason)
# 2025-08-09 wildfire natural vegetation 100%
# 2025-07-19 crop_burning cropland 92%, natural vegetation 8%, 11 hotspots over 1 day
```

| `kind` | When |
|---|---|
| `wildfire` | natural vegetation (trees, shrubs, grassland, wetland) ≥ 60% |
| `other` | built-up or bare ground ≥ 50% |
| `crop_burning` | cropland ≥ 40%, at most 15 hotspots over 2 days |
| `cropland_fire` | the same land, but a larger or longer event |
| `mixed`, `unknown` | none of the above; no land cover (the sea) |

The thresholds are in `BurningRules`; up to 0.12.0 they were natural ≥ 50%
and cropland ≥ 70% with natural ≤ 15%. They say what the map says under the
pixels, not why the land burnt.

**Measured against the EFFIS burnt areas**
([`docs/validate_burning.py`](./docs/validate_burning.py)). The truth is
the EFFIS burnt-area database (© European Union, CC BY 4.0): perimeters
mapped from satellite images, each with the CORINE shares of the land that
burnt. A perimeter at least 90 % agricultural is *cropland*, at least 90 %
natural is *natural*; the event is the VIIRS detections inside it. The
rules were chosen on Italy 2016-2020 and scored on 2021-2025, which the
choice never saw:

| Italy 2021-2025, 1,196 burnt areas VIIRS saw | precision | recall |
|---|---:|---:|
| `wildfire` on natural land (1,108), rules now | 94.5% (1,091 / 1,154) | 98.5% |
| `wildfire`, rules of 0.12.0 | 94.1% (1,094 / 1,163) | 98.7% |
| `crop_burning` or `cropland_fire` on cropland (88), rules now | 62.5% (25 / 40) | 28.4% |
| crop, rules of 0.12.0 | 75.0% (3 / 4) | 3.4% |

Precision is among the pure perimeters, where natural outnumbers cropland
about 12 to 1: it is not the precision over every event of a season.
The old rules almost never said crop on a field fire because WorldCover
does not see most of what CORINE calls agricultural: under the cropland
perimeters it reads 49 % grassland (pastures, fallow), 24 % trees (olive
groves, orchards) and only 22 % cropland, against 2 % under the natural
ones. Counting grassland as crop does not help: the best rules of that
kind on 2016-2020 lost 16 points of wildfire recall on 2021-2025, with crop
precision at 22 %. So grassland stays natural; what changed is how much
cropland it takes (40 %) and that natural vegetation under 60 % no longer
blocks the crop rule. One caveat on the method: the constraint that picked
these rules (wildfire recall at least 95 % on 2016-2020) was added after
that first test, so their 2021-2025 numbers are not fully blind; the
script prints both picks. Most fires on cropland still come out `wildfire` or
`mixed`; what the rule says `crop` is right about two times in three.
What EFFIS cannot check: why a field burnt (stubble burning or an
accident: `crop_burning` and `cropland_fire` differ only by the size of
the event), and fires under ~30 ha, which it rarely maps.

On Italy 2025 ([`docs/landcover_italy.py`](./docs/landcover_italy.py), 400
events: 2 s on the downloaded tiles, 36-42 s from the bucket, see below),
with the rules of 0.12.0 in brackets:

| VIIRS events, Italy 2025 | wildfire | mixed | crop burning | cropland fire | other |
|---|---:|---:|---:|---:|---:|
| the 100 largest | 69% (75%) | – (14%) | 26% (10%) | 5% (1%) | – |
| 300 at random | 39% (48%) | 6% (25%) | 42% (15%) | – | 12% (12%) |

What the 12 % `other` are (36 of the 300): not quarries, landfills or
beaches, but the faintest detections. 26 are a single hotspot, 26 seen by
day only, with a median FRP of 3.3 MW; all 36 are on built-up land. 11
fall in or next to a cell the static mask of 2012-2024 knows; 30 are
north of 44° N, mostly in the towns and industrial areas of the Po plain.
Some of the night ones sit on steelworks (Taranto, Piombino). The others,
a weak pixel on a roof or a yard by day, may be small industrial heat or a
false alarm of the hot surface; there is no truth to tell them apart, and
the label `other` says just that. (Before the volcanic rule the sample
was another draw of 300: 47 `other`, 43 single, 33 by day, the night ones
at the Sarroch refinery, the Terni steelworks and Colleferro.)

Crop burning comes from June to October, after the harvest; the clearest
cases are on the Apulian plain, on 92-96% cropland. The Etna lava flow of
February 2025, without the volcanic rule the largest "wildfire" of the
year (the map sees vegetation on the volcano's flanks, 86%), is `volcanic`:
`classify_burning` says so when at least half of an event's hotspots are
within 8 km of an active volcano, and `select()` drops them before.

Reading from the bucket costs about half a second per new 1024-pixel
block: fine for alerts, slow for a country's whole year. For bulk work,
download the whole tiles once and read them from disk:

```python
from firms_client import WorldCover, classify_burning_async, download_worldcover

report = await download_worldcover((6, 35, 19, 48))  # Italy: 23 tiles, 1.3 GB, once
report.downloaded, report.skipped, report.missing, report.failed  # missing: open sea, not an error
with WorldCover.synced() as land:  # the tiles there, else the bucket; or WorldCover(source=…)
    verdict = await classify_burning_async(event, land)  # in a thread: the loop is not blocked
```

The tiles go under `worldcover/` in the data directory, streamed to `.part`
and renamed when whole; a tile already there is not asked again, so a
second run costs one request per sea tile (two over Italy, 1 s). No
`rasterio` is needed to download them. `classify_burning_async` runs
`classify_burning` in a worker thread; calls may be gathered on one
`WorldCover`, which reads one at a time (a GDAL dataset is not safe across
threads), so they free the loop but do not run faster.

Measured on 2026-12-03 (macOS, 16 cores, 16 GB; the 400 events
of `docs/landcover_italy.py`, Italy 2025; each line a fresh process):

| | from the bucket | from the downloaded tiles |
|---|---:|---:|
| download of the 23 Italian tiles (1.3 GB) | – | 232 s, once |
| 400 events, `sample=10`, `radius_m=190` (the default) | 36-42 s (3 runs) | 1.6-2.9 s (5 runs) |
| `GDAL_CACHEMAX=16` (MB) | 40 s | 1.4-2.3 s (4 runs) |
| `GDAL_CACHEMAX=1024` | 38 s | 1.6-2.4 s (4 runs) |
| `sample=1` (one hotspot an event) | 37 s | 1.8 s |
| the event's centre only, `radius_m=95` | 38 s | 1.8 s |

The verdicts from the bucket and from the tiles are the same, all 400. The
GDAL block cache makes no measurable difference, from 16 MB to 1 GB (the
default is 5% of RAM): each event reads a window of about 40 by 40 pixels,
and the events are sorted by place, so the blocks reused are few and
recent. A faster mode buys little and changes verdicts:
`sample=1` changes 26 of 400 (13 of the 100 largest; mostly `wildfire` to
`mixed` and `mixed` to `crop_burning`), the centre alone at 95 m changes 63,
for a few seconds saved from the bucket and about one locally. So there is no fast mode: the
download is what pays. On an earlier day the same 400 events took 129 s
from the bucket: its time depends on the connection, the local time does
not.

### Answers as data, for an AI

A model words an answer; it should never make one. `firms_client.facts`
computes the answer and returns it as a dict, each number next to the window
and product it describes, the files it was read from, the licence and the
notes it must be passed on with:

```python
from datetime import date

from firms_client import VIIRS_SNPP, check_text, facts, fetch_archive
from firms_client.landcover import WorldCover

rows = await fetch_archive(client, VIIRS_SNPP, 2023, "Italy")  # None if not published
with WorldCover.synced() as land:
    answer = facts.area(
        rows,
        (13.05, 38.0, 13.5, 38.25),
        start=date(2023, 7, 23),
        end=date(2023, 7, 27),
        product="viirs-snpp",
        land=land,
    )
# {"measured": true, "detections": 318, "fires": 294, "fire_days": 4, "events": 32,
#  "largest_events": [{..., "hotspots": 84, "land": {...}}],
#  "window": {...}, "sources": [...], "licence": [...], "notes": [...]}

text = my_model(question, answer)  # any model, any prompt
check_text(text, answer, lang="it")  # ["318"] if it wrote 318 fires: not a figure of the facts
```

- `facts.area`, `facts.place` (how far to trust a detection here, and the
  land), `facts.event` (the bulletin facts of one event, with what burnt)
  and `facts.seen` (how often FIRMS sees a fire of that size).
- **Not measured is not zero.** `facts.area(None, ...)`, for an archive not
  published, says `"measured": false` with null counts; a place with no mask
  and no land cover has a null score. A text that writes "0 fires" there is
  wrong, and `check_text` flags the 0.
- `check_text` reads English and Italian numbers, percentages as shares and
  dates as their parts; numbers of the question are allowed. It cannot tell
  a number said of the wrong fact: 318 *fires* when 318 are the
  *detections* passes.

`benchmarks/faithful.json` measures that last part: nine questions, in
English and Italian, on the crops of the known cases, each with a faithful
and a faulty answer written by hand, every number labelled with the fact it
is said of. `make faithful` (CI) scores them: faithful, approximate (a round
number), question, and the faults unmeasured, rounded, swapped, invented.
On the faulty answers `check_text` alone catches 13 of the 21 faults; the 8
it misses are numbers that exist in the facts, said of the wrong one. A
model's answers can be added with `ask` and `label` (paid, #24).

### A note for a trigger

Something watches an area, and someone must be told what the satellite saw
there in the last days. `note_facts` composes it from what the library
measures: the fires in the area (a box, or a polygon of plain
coordinates), how far the place of the largest events can be trusted, how
often FIRMS sees a fire of that size, and **the days of the window the
satellite had no data**. On those days no detection says nothing.

```python
from datetime import date

from firms_client import missing_days, note_facts, write_note

down = await missing_days(client)  # the service's own table of days with no data
facts = note_facts(
    rows,
    (13.0, 38.0, 13.5, 38.3),
    start=date(2022, 7, 24),
    end=date(2022, 7, 30),
    product="viirs-snpp",
    missing=down,
)
note = await write_note(facts)  # or write_note(facts, ClaudeWriter(), lang="it")
print(note.text)
# From 2022-07-24 to 2022-07-30 FIRMS (viirs-snpp) saw 4 detections of vegetation
# fires in the area on 2 days, in 2 events. … On 4 of the 7 days of the window
# (2022-07-27 to 2022-07-30) VIIRS_SNPP has no data in FIRMS: on those days a fire
# is not measured, not absent. This is not an alert.
```

`verdict` is `fires_seen`, `no_fire_seen` or `not_measured` (nothing read,
or no day of the window with data): never «no fire». Without a writer the
text is composed by code. A writer's text is checked: a number that is not
in the facts, or the days with no data left out, and it is asked again;
if it still strays, the code's sentence is returned, with the reason in
`note.problems`. What the check cannot see is a true number said of the
wrong fact, as for `check_text`. The trigger, its thresholds and what to
do next are the application's.

### Grounded alert bulletins

When the trigger finds a new event, an LLM can draft the few lines an
operator needs, in their language. Code gathers the facts; the model only
writes; every number and place in the draft is then checked against the
facts. With `pip install 'firms-client[claude]'`:

```python
from firms_client import ClaudeWriter, Place, bulletin_facts, draft_bulletin

places = [
    Place("Caltanissetta", 37.4901, 14.0629),
    Place("Enna", 37.5670, 14.2795),
]  # your gazetteer
facts = bulletin_facts(
    event,
    places=places,
    mask=mask,
    anomaly=season,
    region="Sicily",
    season_of="vegetation-fire detections in all of Italy in July",  # what `season` counts
)
draft = await draft_bulletin(facts, ClaudeWriter(), language="it")

if draft.grounded:
    print(draft.as_text())  # a draft for the operator, never a public alert
else:
    print(draft.problems)  # e.g. ["number '300' is not in the facts", "place 'Corleone' ..."]
```

- `bulletin_facts` has the event (first and last time seen, peak and total
  FRP, overpasses, satellites, day and night detections), the nearest
  places from **your** gazetteer with distance and direction, the
  static-source verdict when the mask knows the place, the season's
  anomaly with `season_of` (what it counts: without it, the model gave a
  national count to the region or "the area" in 10 of 12 drafts), and the
  caveats. The model is never asked where places are.
- `draft_bulletin` asks for structured output (`BULLETIN_SCHEMA`) and runs
  `check_grounding`: numbers must be facts or facts rounded (a share of 0.463
  may be written "46%", a time "11.23", a date "22.07.2025", a year "'25"),
  places must be in the facts. A draft that strays is sent back once with
  the list of problems; if it still strays, `grounded` is false and
  `problems` says why. It does not check directions, nor what a sentence
  says a number is: an operator reads the draft.
- `ClaudeWriter` calls Claude Opus 5.5 through the Anthropic API, with
  refusals retried server-side on Anthropic's recommended fallback
  (`fallbacks="default"`). Credentials come from the environment
  (`ANTHROPIC_API_KEY`). Any other model works: a writer is just an async
  `(system, facts_json, schema) -> dict`.

**How well it works.** Checked against the live API on 3 December 2026
with an eval set of 24 real events of the Italian archives, 2023-2025
([`benchmarks/bulletins.json`](./benchmarks/bulletins.json): 10 wildfires,
5 crop burnings, 2 fires on cropland, 2 mixed, 5 static sources (Taranto,
Priolo, Etna twice, Stromboli); half with the month's anomaly, half in
Italian), run by [`benchmarks/bulletins.py`](./benchmarks/bulletins.py).
The request as `ClaudeWriter` sends it (beta
`server-side-fallback-2026-07-01`, `fallbacks="default"`,
`output_config.format` and `effort`) was accepted every time: 123
requests, all `stop_reason: end_turn`, no fallback, every draft parsed
against `BULLETIN_SCHEMA`.

| Claude, effort | grounded at the first draft | after the retry | directions wrong | $ per bulletin | median s |
|---|---:|---:|---:|---:|---:|
| Opus 5.5, medium (0.12.0 checker) | 11 of 24 | 24 of 24 | 2 of 88 | 0.045 | 10.8 |
| Opus 5.5, medium (this checker) | 24 of 24 | 24 of 24 | 5 of 108 | 0.035 | 10.9 |
| Opus 5.5, medium, prompt saying how to read `direction` | 8 of 8 | 8 of 8 | **0 of 41** | 0.029 | 10.4 |
| Opus 5.5, low, same prompt | 8 of 8 | 8 of 8 | 2 of 39 | 0.023 | 7.8 |
| Sonnet 5.5, medium, same prompt | 8 of 8 | 8 of 8 | 17 of 33 | 0.010 | 5.6 |
| Sonnet 5.5, low, same prompt | 8 of 8 | 8 of 8 | 10 of 36 | 0.010 | 5.6 |

All 46 problems of the 0.12.0 checker on first drafts were false alarms: a
land-cover share written as a percentage (0.463 as "46%"). They made 13 of
24 bulletins cost a second request. A bulletin is about 1,700 input and
1,100 output tokens on Opus 5.5 at medium effort (about 400 of thinking),
3 US cents. The directions are counted by a heuristic of the eval
("12 km south-east of Enna" against the facts); Sonnet 5.5 turned them
around in up to half of the places even with the prompt, so the default
stays Opus 5.5 at medium effort.

### A wildfire trigger

```python
async def watch(client: httpx.AsyncClient, map_key: str, bbox: BBox) -> None:
    seen: set[tuple[float, float, date, int]] = set()
    while True:
        for source in ("VIIRS_SNPP_NRT", "VIIRS_NOAA20_NRT", "VIIRS_NOAA21_NRT"):
            for h in select(await fetch_area(client, map_key, source, bbox), min_frp_mw=5.0):
                key = (h.latitude, h.longitude, h.acq_date, h.acq_time)
                if key not in seen:
                    seen.add(key)
                    print(f"🔥 {h.latitude:.3f}, {h.longitude:.3f}  {h.frp_mw} MW  {source}")
        await asyncio.sleep(15 * 60)
```

### Bring your own HTTP

`archive_url`, `archive_filename`, `area_url`, `is_hotspot_csv` and
`parse_csv` are pure: download with anything, parse with this.

```python
from firms_client import VIIRS_SNPP, archive_url, parse_csv

url = archive_url(VIIRS_SNPP, 2025, "Greece")
rows = parse_csv(requests.get(url, timeout=120).text)
```

---

## What the service has, and lacks

`firms status Italy` says, before you read an empty answer as «no fire»:

* the last year of each country archive (the current year is never there:
  the area API covers it);
* the days each satellite has **no data** in FIRMS, from the service's own
  table: VIIRS S-NPP has none from 27 July to 10 August 2022, in the middle
  of the fire season, and on stretches of 2024 and 2026. A fire on such a
  day is not measured, not absent (`missing_days()` in Python);
* with a MAP_KEY, the transactions left and the first and last date of
  each source. Read the last date: on 3 December 2026 `VIIRS_SNPP_NRT`
  ended on 2 November, and the missing-data table listed none of those
  days.

`check_columns(header)` compares a CSV header with the columns the library
reads, and a weekly CI job (`make live`) runs these checks against the real
service, so a change of contract is a red build, not missing values.

### Getting a MAP_KEY

The archives need no key; the near-real-time area API does. It is free:

1. open https://firms.modaps.eosdis.nasa.gov/api/map_key/ and choose
   **Get MAP_KEY**;
2. type your e-mail address: the key (32 lowercase letters and digits)
   arrives by e-mail;
3. put it in `.env` as `FIRMS_MAP_KEY=…`, or in the environment, and check
   it with `firms status Italy`.

It allows 5,000 transactions per 10 minutes. An area request costs two
for each day asked, whatever the box (measured with `map_key_status()`,
which costs none). Treat it as a password: never
in code or in a repository. In CI it is the `FIRMS_MAP_KEY` secret.

---

## How far to trust it

FIRMS publishes no map of how much its detections can be trusted.
`firms_client.reliability` makes one from outside, declared as an
estimate, and answers two different questions.

**No detection here: was there no fire?** Not necessarily. On 10,290 EFFIS
burnt areas in Italy (mapped from satellite images of the burnt land, not
from FIRMS), the share with at least one VIIRS S-NPP detection inside. The
401 that burnt on days with no S-NPP data in FIRMS are left out: nothing was
observed then (see `missing_days()` below).

| Burnt area | 2016-2021 | 2022-2025 |
|---|---|---|
| under 30 ha | 35 % | 20 % |
| 30 to 100 ha | 70 % | 58 % |
| 100 to 300 ha | 83 % | 76 % |
| 300 to 1,000 ha | 92 % | 87 % |
| 1,000 ha or more | 98 % | 96 % |

```python
from firms_client import seen

seen(50).describe()
# 'In Italy, 2022-2025, viirs-snpp saw 58% of the fires of 30 to 100 ha
#  (696 of 1203 EFFIS burnt areas): no detection is not no fire.'
```

The share fell after 2021 at every size. Part of it is the days with no
S-NPP data (27 July to 10 August 2022, stretches of summer 2024), now left
out; the rest we cannot explain. EFFIS maps many more small fires since
about 2020, but that changes the mix, not the share within one size. The table ships with the package
(`data/detection.json`, with its source); `tools/build_detection.py` builds
it again. It is VIIRS S-NPP alone, the only VIIRS with country archives:
the near-real-time feed adds NOAA-20 and NOAA-21 and sees more.

**A detection here: is it a vegetation fire?** `trust()` scores a place from
the parts it knows, and says why:

```python
from firms_client import WorldCover, fetch_static_mask, trust

mask = await fetch_static_mask(client, "Italy", today=date.today())
with WorldCover.synced() as land:
    trust(40.515, 17.195, mask=mask, land=land)
# score 0.0: static land source, 545 fire-days over 14 years in the archives;
#            built-up or bare ground 87%: hot surfaces and industry look like fires
```

`.common()` gives the same answer as a `limen_common.Reliability`, the
scale every Limen library shares: the same score and reasons, not measured
when the score is `None`, and a `level` on the shared cut-offs (fair from
0.4, good from 0.7).

* `static`: 0 in a cell the static mask learnt (industry, flares, volcanoes);
* `land`: WorldCover around the place, by the rules of `classify_burning`:
  natural vegetation or cropland 1; a mix with less than 60 % natural
  vegetation and less than 40 % cropland 0.3, where crop burning and
  wildfire cannot be told apart; built-up or bare ground 0.2; mostly water
  or snow 0.

The score is the lowest part known, reliable from 0.5. With no part known
it is `None`, **not measured**: never 0, never 1. From a shell:
`firms trust 40.515 17.195 --country Italy --area-ha 50`.

What it cannot see: clouds and smoke on a given day (FIRMS has no cloud
mask), why a field burnt, other countries (the table is Italy's).

---

## Known cases: what the library gets right, and what it does not

Forty-one checks on places and seasons where a source independent of
FIRMS says what happened: two wildfires (Montiferru 2021, Palermo 2023), a
steelworks (Taranto), a lava flow (Etna, February 2025), the open sea, the
two worst Italian seasons in the archives (2017 and 2021, by EFFIS), and ten
burnt areas of the EFFIS database whose land was at least 90 % agricultural
or 90 % natural; on eight of them, `trust()` too, and on all ten the
cropland under the fire-days per 1 km cell (`cell_stats()`). The expected ranges come
from each source, never from FIRMS; a check that fails stays in the table.

| Case | Check | Expected | Measured | |
|---|---|---|---|---|
| montiferru | a wildfire: kept as vegetation fire | share kept ≥ 0.9 | 0.994 | ✅ |
| montiferru | the largest event reaches Cuglieri | contains ≥ 1 | 1 | ✅ |
| montiferru | about 13,000 ha: at least 10 km across | extent_km ≥ 10.0 | 13.747 | ✅ |
| palermo | wildfires: kept as vegetation fires | share kept ≥ 0.9 | 0.925 | ✅ |
| palermo | many separate fires around the city | events ≥ 5 | 32 | ✅ |
| taranto | with the archive's type: almost nothing kept | share kept ≤ 0.05 | 0.034 | ✅ |
| taranto | type hidden, as in the area API: the mask drops it | share kept ≤ 0.05 | 0 | ✅ |
| taranto | a detection on the steelworks is not a fire | score ≤ 0.49 | 0 | ✅ |
| etna | with the archive's type: no vegetation fire | share kept ≤ 0.05 | 0 | ✅ |
| etna | type hidden, with the mask: no vegetation fire | share kept ≤ 0.05 | 0 | ✅ |
| etna | a detection on the 2025 lava flow is not a fire | score ≤ 0.49 | 0 | ✅ |
| tirreno | no fire found | fires ≤ 0 | 0 | ✅ |
| tirreno | and says that it cannot prove there was none | presence_only ≥ 1 | 1 | ✅ |
| tirreno | with no mask and no land cover: not measured | not measured | not measured | ✅ |
| season-2021 | among the three worst years of 2012-2025 | rank ≤ 3 | 3 | ✅ |
| season-2017 | among the three worst years of 2012-2025 | rank ≤ 3 | 1 | ✅ |
| sindia-2021 | classified as a fire on cropland | crop_burning or cropland_fire | crop_burning: cropland 59%, natural vegetation 41%, 1 hotspots over 1 day | ✅ |
| sindia-2021 | per cell: mostly cropland under the fire-days | cropland under the fire-days ≥ 0.5 | 0.593 | ✅ |
| polizzi-2022 | classified as a fire on cropland | crop_burning or cropland_fire | no detection inside the perimeter | ❌ |
| polizzi-2022 | per cell: mostly cropland under the fire-days | cropland under the fire-days ≥ 0.5 | not measured | ❌ |
| pietraperzia-2023 | classified as a fire on cropland | crop_burning or cropland_fire | crop_burning: cropland 71%, natural vegetation 29%, 1 hotspots over 1 day | ✅ |
| pietraperzia-2023 | per cell: mostly cropland under the fire-days | cropland under the fire-days ≥ 0.5 | 0.707 | ✅ |
| aragona-2024 | classified as a fire on cropland | crop_burning or cropland_fire | crop_burning: cropland 62%, natural vegetation 38%, 15 hotspots over 2 days | ✅ |
| aragona-2024 | per cell: mostly cropland under the fire-days | cropland under the fire-days ≥ 0.5 | 0.578 | ✅ |
| irsina-2025 | classified as a fire on cropland | crop_burning or cropland_fire | cropland_fire: cropland 88%, natural vegetation 12%, 21 hotspots over 1 day | ✅ |
| irsina-2025 | per cell: mostly cropland under the fire-days | cropland under the fire-days ≥ 0.5 | 0.86 | ✅ |
| san-luca-2021 | classified as a wildfire | wildfire | wildfire: natural vegetation 100% | ✅ |
| san-luca-2021 | natural land: a detection here can be read as a fire | score ≥ 0.5 | 1 | ✅ |
| san-luca-2021 | per cell: almost no cropland under the fire-days | cropland under the fire-days ≤ 0.1 | 0 | ✅ |
| piazza-armerina-2022 | classified as a wildfire | wildfire | wildfire: natural vegetation 99% | ✅ |
| piazza-armerina-2022 | natural land: a detection here can be read as a fire | score ≥ 0.5 | 1 | ✅ |
| piazza-armerina-2022 | per cell: almost no cropland under the fire-days | cropland under the fire-days ≤ 0.1 | 0.004 | ✅ |
| palermo-2023 | classified as a wildfire | wildfire | wildfire: natural vegetation 100% | ✅ |
| palermo-2023 | natural land: a detection here can be read as a fire | score ≥ 0.5 | 1 | ✅ |
| palermo-2023 | per cell: almost no cropland under the fire-days | cropland under the fire-days ≤ 0.1 | 0 | ✅ |
| monte-verna-2024 | classified as a wildfire | wildfire | wildfire: natural vegetation 100% | ✅ |
| monte-verna-2024 | natural land: a detection here can be read as a fire | score ≥ 0.5 | 1 | ✅ |
| monte-verna-2024 | per cell: almost no cropland under the fire-days | cropland under the fire-days ≤ 0.1 | 0 | ✅ |
| san-giovanni-rotondo-2025 | classified as a wildfire | wildfire | wildfire: natural vegetation 100% | ✅ |
| san-giovanni-rotondo-2025 | natural land: a detection here can be read as a fire | score ≥ 0.5 | 1 | ✅ |
| san-giovanni-rotondo-2025 | per cell: almost no cropland under the fire-days | cropland under the fire-days ≤ 0.1 | 0 | ✅ |

**39 of 41** checks pass.

The Etna lava flow ([#15](https://github.com/agent-engineering-studio/firms-client/issues/15))
passes now: FIRMS types 44 % of its detections as vegetation fires, and
the static mask learnt from the years before let 15 % through; within
8 km of the summit of an active volcano `select()` keeps none of them.

What the failures say:

- **Fires on cropland** ([#17](https://github.com/agent-engineering-studio/firms-client/issues/17)):
  where EFFIS says the land was at least 90 % agricultural (CORINE),
  `classify_burning` gets 4 of 4 right that FIRMS saw, and wildfires on
  natural land 5 of 5. Up to 0.12.0 it got 1 of 4: Sindia, Pietraperzia
  and Aragona came out `mixed` (WorldCover 59-71 % cropland, the rest
  grassland, against a limit of 15 % natural vegetation). The thresholds
  were then fitted on the EFFIS perimeters of 2016-2020, never on these
  cases, and scored on all of 2021-2025 (see *Crop burning or wildfire?*):
  on these ten cases they were not tuned. Two of the three rest on a single
  detection inside the perimeter (Sindia, Pietraperzia), and all three are
  called `crop_burning` because few detections fell inside: the split
  between `crop_burning` and `cropland_fire` is by the event's size, and
  EFFIS cannot check it. The continuous share says more than the label: per
  1 km cell (`cell_stats()`), the cropland under the fire-days is 0.58-0.86
  on the four agricultural fires FIRMS saw and 0-0.004 on the five
  wildfires. A model can use that number; a yes-or-no label throws it away.
- **A fire FIRMS missed**: Polizzi Generosa, 6 July 2022, 876 ha by EFFIS,
  and not one VIIRS S-NPP detection inside the perimeter in three days
  (Sindia, 914 ha, has three). The library cannot classify what it did not
  see: the answer is «not measured», and it counts as a failure, not as
  «no fire».

`trust()` scores the Etna lava flow 0, as it should, but for a reason that
is itself wrong: the static mask learnt that cell as offshore (FIRMS
`type` 3, 4 fire-days in 2 years). FIRMS types some detections on the
flanks of Etna as offshore platforms. A learnt cell keeps its own verdict;
the volcanic rule speaks where the mask learnt nothing.

Taranto's steelworks is dropped with the archive's `type`, and with the
type hidden, as in the area API, the mask drops it too, and with it the 30
detections FIRMS typed as vegetation inside the same box: the mask cannot
tell a fire next to a factory from the factory (`label(..., spare_frp_mw=)`
leaves strong ones alone).

What is not there yet:

- **why the land burnt**: EFFIS says what land burnt, not whether it was
  stubble burning or an accident, and it maps only fires of about 30 ha and
  more; small stubble fires have no open truth we know of (municipal fire
  cadastres record woods and pastures, not arable land);
- **trust on agricultural land**: `trust()` is checked where the sources say
  what to expect (a steelworks, lava, the sea, natural land); on cropland
  the expectation would come from the failures above, so it is not scored;
- **MODIS and the near-real-time area API**: every case is a VIIRS S-NPP
  archive; the area API is checked live in phase 3.

The data are small crops of open sources, committed in `benchmarks/data/`
with their source: the FIRMS country archives (the archive's own lines),
the EFFIS burnt-area perimeters (© European Union, 1995-2025, CC BY 4.0)
and ESA WorldCover 2021 (CC BY 4.0) only around the detections.
`benchmarks/cases.toml` cites the source of every range and the rule that
picked the EFFIS cases. `make bench` scores them offline, as CI does on
every change; `make bench-data` downloads and crops them again.

---

## The traps we already fell into

| You might think | What is true |
|---|---|
| the archive needs an Earthdata login and arrives by e-mail | yearly CSVs per country are **static and open**: no account, no key |
| every satellite has a country archive | `modis` (2000-) and `viirs-snpp` (2012-) do; `viirs-noaa20` / `noaa21` do not |
| high confidence means fire | a steelworks is hot for real and comes through at **high** confidence |
| a confidence filter is enough | only the `type` column says *what* burned: 0 vegetation, 1 volcano, 2 industry, 3 offshore |
| confidence is one format | MODIS writes a 0-100 percentage, VIIRS `l`/`n`/`h` or `low`/`nominal`/`high` |
| a missing year is an empty file | it is a 404 with a JSON body; an error with status 200 is caught too |
| a bad MAP_KEY returns JSON | it is HTTP **400** with plain text `Invalid MAP_KEY.` |
| the date in the area API ends the window | it **starts** it: `DATE .. DATE + days - 1`; without a date, the window ends today |
| `type` 0 is always vegetation | a **lava flow** outside the volcano mask is `type` 0 too: Italy's largest 2025 "vegetation fire" event, 16-21 February, is on the flank of Etna; `select()` now drops what is within 8 km of an active volcano |
| near-real-time rows say what burned | the `*_NRT` sources have **no `type`** column (all four): a steelworks looks like a fire; use a static-source mask. The `*_SP` sources have it |
| a country's mask cleans any box | it knows that country only: over `6,36,19,47.6`, 40 of the 56 NOAA-20 rows of 5 days left without `type` by Italy's mask were in Algeria (Skikda), Tunisia, Croatia and Bosnia. Clip the box to the country |
| every NRT source runs up to today | `VIIRS_SNPP_NRT` has no data after 2026-11-02; ask `data_availability()`, the missing-data table does not say it |
| a transaction is a request | an area request costs **two per day** asked, whatever the box: 10 for 5 days |
| no hotspot means no fire | FIRMS is presence-only: clouds, smoke and the overpass time hide fires |

All checked against the live service on 3 November 2026; the area API rows (date, `type`, masks, sources, transactions) on 3 December 2026.

---

## API at a glance

| Name | Kind | What it does |
|---|---|---|
| `fetch_archive(client, product, year, country, directory=None)` | async | one year of a country, parsed; `None` if not published |
| `fetch_archive_csv(…)` | async | the same, as raw CSV text |
| `download_archive(…)` | async | the CSV's `Path` in the data directory, downloaded if missing |
| `fetch_area(client, map_key, source, bbox, *, days=1, on_date=None, retry=None)` | async | detections over a bbox, 1-5 days |
| `fetch_area_range(client, map_key, source, bbox, start, end, *, retry=None)` | async | any date range, in 5-day requests |
| `limen_common.http.RetryPolicy(retries=3, backoff_s=1.0, max_backoff_s=30.0, …)` | type | opt-in retries for every fetch (`retry=`); `RetryPolicy` is its deprecated 0.12 name |
| `cluster(hotspots, *, radius_m=750.0, gap_days=1)` | pure | hotspots → `list[FireEvent]`, largest first |
| `summarize(hotspots, *, top_events=10, top_cells=5, …)` | pure | a JSON-ready digest, a few KB, for people and LLMs |
| `fetch_static_mask(client, country, *, product, first_year, last_year, rules, today)` | async | the static-source mask of a country, built once and cached |
| `build_static_mask(hotspots, rules)`, `StaticMask.label/verdict/save/load`, `MaskRules` | pure | the same from rows you have |
| `static_model()` → `StaticModel.probabilities/label`, `static_features`, `StaticFeatures`, `STATIC_FEATURES` | pure | the probability that a detection is a static source, for places with little history |
| `season_anomaly(client, country, year, *, month, bbox, product, last_year, today)` | async | a year or month against the other archive years |
| `anomaly(series, year)` → `Anomaly` | pure | the same for any `{year: value}` series |
| `bulletin_facts(event, *, places, mask, anomaly, burning, region, season_of)`, `Place`, `nearest_places` | pure | the facts a bulletin may use |
| `draft_bulletin(facts, writer, *, language, retries)` → `Bulletin`, `check_grounding` | async / pure | an LLM draft, checked against the facts |
| `ClaudeWriter(client=None, *, model="claude-opus-5-5", effort="medium")` | extra `[claude]` | a writer on the Anthropic API |
| `classify_burning(event, land, rules)` → `BurningVerdict`, `event_land_cover`, `BurningRules` | pure | crop burning, wildfire, volcanic or other, by land cover |
| `classify_burning_async(event, land, rules)` → `BurningVerdict` | async | the same in a worker thread, for an event loop |
| `WorldCover(source=…, year=2021)` | extra `[landcover]` | ESA WorldCover 10 m, read in place |
| `to_geojson(hotspots)`, `to_csv(hotspots)` | pure | a GeoJSON `FeatureCollection`, a CSV of every field |
| `select(hotspots, *, vegetation_only, min_confidence, min_confidence_pct, min_frp_mw, volcano_km)` | pure | keep what looks like a fire |
| `near_volcano(lat, lon, *, radius_km)` → `NearVolcano`, `active_volcanoes()` → `tuple[Volcano, ...]` | pure | the active volcano within 8 km, from the Smithsonian GVP list |
| `parse_csv(text)` | pure | CSV text → `list[Hotspot]` |
| `confidence_level(raw)` | pure | MODIS % or VIIRS level → `"low"` / `"nominal"` / `"high"` |
| `is_hotspot_csv(text)` | pure | is this a hotspot CSV, or an error page? |
| `archive_url`, `archive_filename`, `area_url`, `area_windows`, `archive_years` | pure | URLs, file names, 5-day windows, year ranges |
| `default_directory()` | pure | `$FIRMS_CLIENT_DATA_DIR`, `$FIRMS_DATA_DIR`, `$DATA_ROOT/firms-client`, else `~/.cache/firms-client` |
| `local_date(acq_date, acq_time, tz)`, `acquired_at(acq_date, acq_time)`, `LOCAL_TZ` | pure | the local day of a detection (Europe/Rome), its UTC instant; `Hotspot.acq_date_local` |
| `redact(text, *keys)`, `firms_client.redaction` | pure | the MAP_KEY out of a text, an exception, a log record |
| `init(directory=None, *, country, years, bbox, products, client, retry)` → `InitReport` | async | archives and whole WorldCover tiles, once, resumable; `download_worldcover_tile`, `worldcover_tiles` |
| `download_worldcover(bbox, directory=None, *, year, client, retry)` → `InitReport` | async | the whole WorldCover tiles of a box alone, resumable, no `rasterio` |
| `MODIS`, `VIIRS_SNPP`, `ARCHIVE_PRODUCTS`, `NRT_SOURCES`, `SP_SOURCES`, `MAX_AREA_DAYS` | constants | products and sources |
| `VEGETATION_FIRE`, `ACTIVE_VOLCANO`, `STATIC_LAND_SOURCE`, `OFFSHORE` | constants | the `type` values |
| `Hotspot`, `FireEvent`, `ArchiveProduct`, `BBox` (`limen_common.BBox`), `BoxLike`, `ConfidenceLevel` | types | |
| `ATTRIBUTION`, `TYPE_NAMES` | constants | the NASA acknowledgement, names for `type` |
| `read_csv(text, *, mask, vegetation_only, min_confidence, …)` → `CsvReading` | pure | parse, label with the mask, select; with the count of the rows dropped |
| `area_error(status_code, text)` | pure | why an area API answer is not data, or `None`: for your own HTTP layer |
| `ArchiveProduct.sp_source`, `archive_product_of(filename)`, `last_archive_year(today)`, `archive_years_complete(wanted, found)` | pure | the `*_SP` source of an archive, the product of a file name, which years to ask and whether they all came |
| `static_mask_from_archives({year: text}, *, country)`, `static_mask_filename(country, first, last)` | pure | the mask from archives you fetched yourself, and its file name |
| `WorldCover.local(directory=None)`, `worldcover_path(url, directory=None)`, `WORLDCOVER_DIR` | pure | the local tiles and never the bucket (`None` when there is none); where a tile lives |
| `LaeaGrid.anchored(cell, south_west, *, size_m)`, `grid.misplaced(centres)` | pure | a grid kept in a table, rebuilt from one cell and checked on a sample |
| `total_frp(hotspots, *, include_untyped=False)` → `FrpTotal \| None` | pure | the summed FRP of the vegetation-fire detections, with their count; `None` is not measured |
| `note_facts(rows, area, *, start, end, product, missing, …)`, `note_text(facts, lang)`, `write_note(facts, writer=None)` → `Note`, `check_note` | pure / async | what FIRMS saw in an area and a window, and the days it had no data; worded by code or by a checked writer |
| `ARCHIVE_BASE`, `AREA_API_BASE` | constants | the roots of the country archives and of the area API |
| `within(hotspots, bbox)` | pure | the hotspots inside a bbox: one region of a country |
| `cell_stats(hotspots, grid, *, cells, mask, land)` → `{cell: CellStats}` | pure | fire-days, land under the fires and distance from static sources, per cell |
| `LaeaGrid(size_m=1000, origin=(0, 0))`, `DegreeGrid(step)`, `Grid`, `laea`, `laea_inverse` | pure | the EEA 1 km grid (ETRS89-LAEA) and degree grids, no pyproj |
| `build_training_set(rows, *, grid, start, end, bbox \| cells, mask, missing, land)`, `write_training_csv(table, out)` → `TrainingBalance`, `TRAINING_COLUMNS` | pure | a daily table per cell: fire, no fire, or not observed (never a silent 0), streamed to CSV |
| `day_observed(day, latitude, *, product, missing)`, `grid_cells(grid, bbox)`, `footprint(rows, grid)` | pure | whether FIRMS had data and an overpass that day; the cells of a box; the cells an archive covers |
| `firms_client.answers`: `fire_history`, `archive_digest`, `area_digest`, `season_digest`, `export_geojson`, `fires_in_area`, `event_facts`, `trust_at`, `detection_odds`, `check_answer`, `ANSWER_RULES` | async / pure | answers for an assistant or a tool server, one call per tool (see above) |
| `FirmsError` | exception | FIRMS answered, but not with a hotspot CSV |

Every async function takes **your** `httpx.AsyncClient`: timeouts, proxies,
retries and pooling stay yours.

---

## Contributing

Issues and pull requests are welcome; see [CONTRIBUTING.md](./CONTRIBUTING.md).

```bash
git clone https://github.com/agent-engineering-studio/firms-client
cd firms-client
uv sync
uv sync --all-extras  # the claude and landcover extras too, for their tests
make check   # ruff, mypy --strict, pytest with coverage: the same gate as CI
```

Tests never touch the network: they run against small fixtures cut from
the 2025 Italian archives.

### Ideas to work on

- 🌍 **More archives**: per-country files for other products, if FIRMS
  publishes them; a list of the country names FIRMS accepts.
- 🌋 **Masks for more countries** outside the Mediterranean and the United
  States (Australia, Canada), measured with `docs/evaluate_mask.py`; the
  volcano radius measured on volcanoes other than Etna.
- 📓 **Notebooks**: a national fire history, a burnt-area comparison.

The full plan, including the AI features (answers for assistants, a learned
static-source mask for near-real-time data, fire events, grounded alert
bulletins), is on the [roadmap](https://agentengineering.it/firms-client/roadmap.html).

If you use firms-client in a project or a paper, open an issue and tell us:
we will link it here.

---

## Data licence and credits

FIRMS data are provided by **NASA LANCE / FIRMS** and are free to use;
please acknowledge "NASA FIRMS" in anything you publish, for example:

> We acknowledge the use of data and imagery from LANCE FIRMS operated by
> NASA's Earth Science Data and Information System (ESDIS) with funding
> provided by NASA Headquarters.

The test fixtures are a few rows of the 2025 Italian archives, and the
images in this README are drawn from the full 2025 archives.

Extracted from [Limen](https://github.com/agent-engineering-studio/limen).
See also [egms-client](https://github.com/agent-engineering-studio/egms-client)
for the ground motion of Europe from Sentinel-1.

## License

Code: [Apache-2.0](./LICENSE).
