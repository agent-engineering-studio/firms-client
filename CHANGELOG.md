# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.13.0] - 2026-12-03

Built on limen-common (retry policy, data folder, box, reliability); no
clock in the library; the MAP_KEY out of every message and log; detections
near active volcanoes; crop burning measured against EFFIS and new default
`BurningRules`; training sets; a static-source classifier for places with no
history; WorldCover tiles downloaded in bulk. The area API and `ClaudeWriter`
checked against the live services on 2026-12-03 (#14, #24).

**Breaking:** without `last_year`/`until`, `fetch_static_mask`,
`season_anomaly`, `latest_archive`, `fire_history`, `season_digest`, and
`area_digest`/`trust_at` with `mask_country`, now need `today=` (the
library does not read the clock; the CLI passes it); `last_archive_year`
needs `today`. `select()` drops rows within 8 km of an active volcano
(`volcano_km=None` keeps them). The default near-real-time source of the
CLI, `area_digest` and the demo is `VIIRS_NOAA20_NRT` (S-NPP NRT has had no
data since 2026-11-02). `RetryPolicy` defaults to 3 retries (4 tries).

### Added

- `docs/validate_burning.py`: `classify_burning` against the EFFIS
  burnt-area database (CC BY 4.0), fit on 2016-2020, test on 2021-2025,
  with its data sources cited; the README table replaces "not validated".
- `docs/evaluate_mask.py` prints the time to build the mask, the size of
  its file, which rule masked each type-0 detection, and how many of them
  sit where FIRMS types other detections 1-3. README: the mask measured on
  Greece, Spain, Portugal, France, Turkey and the United States (#16).
- `bulletin_facts(..., season_of=...)`: what the anomaly counts, stored as
  `season.of`. Without it, Opus 5.5 gave a national count to the region of
  the event, or to "the area", in 10 of 12 drafts; with it, in none of 12.
- `benchmarks/bulletins.py` and `benchmarks/bulletins.json`: an eval set of
  24 real events of the Italian archives, 2023-2025 (wildfires, crop
  burning, cropland, mixed land, Taranto, Priolo, Etna, Stromboli; half
  with the month's anomaly, half in Italian), with the places of GeoNames
  `cities5000`. `run` drafts them with Claude (paid), `score` reads the
  saved runs in `benchmarks/bulletins-runs.json`: grounded at the first
  draft and after the retry, problems by kind, directions, tokens, cost.
- Live tests (`pytest -m live`): the date starts the window, the four
  `*_NRT` sources have no `type` and `VIIRS_SNPP_SP` / `MODIS_SP` do, a
  31-day `fetch_area_range` is 7 requests with no duplicate row and both
  edge days, the default source is up to date; with `ANTHROPIC_API_KEY`
  and the `claude` extra, one grounded bulletin on a real event.
- `Hotspot.acq_date_local`: the day of the overpass in Italy (Europe/Rome,
  through `zoneinfo`), next to `acq_date`, which stays the UTC day FIRMS
  writes. `local_date(acq_date, acq_time, tz=LOCAL_TZ)` for another zone,
  `acquired_at(acq_date, acq_time)` and `Hotspot.acquired_at` for the aware
  UTC instant. On the Italian VIIRS S-NPP archives 2012-2025 the night
  passes fall from 23:00 to 02:59 UTC; the 10,012 detections of 23:xx UTC
  (2.9 % of 342,236; 4,855 of the 208,897 fires `select()` keeps, 2.3 %) are
  dated the next day in Rome. None of the 5,076 MODIS detections of 2025 is.
  ([#49])
- `firms_client.redaction`: `redact(text, *keys)` (also `firms_client.redact`),
  `scrub(error, *keys)`, `redacting(*keys)` and `RedactingFilter`. The key is
  replaced by `***` where a FIRMS URL carries it (after `area/csv/` and
  `data_availability/csv/`, the `MAP_KEY=` parameter), and wherever a key
  this library has sent appears (from 8 characters up, kept in memory only,
  so a proxy URL loses it too). ([#49])
- `Reliability.common()`: the answer of `trust()` as a
  `limen_common.Reliability`, the same score and reasons, not measured when
  the score is `None`. Its `level` reads the shared cut-offs (fair from 0.4,
  good from 0.7): the mixed land part (0.3) and built-up ground (0.2) are
  `poor`, a clear place (1.0) `good`. `reliable` keeps `RELIABLE_FROM` (0.5).
  ([#50])
- `FIRMS_CLIENT_DATA_DIR` (`ENV_DATA_DIR_COMMON`): the name every Limen
  library reads for its own folder. `BoxLike`: a `BBox` or a plain 4-tuple,
  what every function taking a box accepts. ([#50])
- Tests: no call in `src/` reads the clock (`date.today()`, `datetime.now()`,
  `time.time()` and the like; the CLI excepted); a failing request
  (connection refused, HTTP 400, 500, an error page echoing the URL) leaves
  no key in the exception, its chain, its request's URL, its traceback, the
  `httpx` log lines or the CLI's message.
- Active volcanoes (`firms_client.volcanoes`, #15): `near_volcano(lat, lon,
  *, radius_km=VOLCANO_RADIUS_KM)` → `NearVolcano` (`volcano`,
  `distance_km`, `describe()`, `as_dict()`) or `None`, and
  `active_volcanoes()` → `tuple[Volcano, ...]`: the 174 volcanoes with an
  eruption since 2012 in the Smithsonian Global Volcanism Program's
  *Volcanoes of the World* (Holocene list, public WFS layer, read on
  2026-12-03; only number, name, country, position and last eruption year
  are kept), shipped as `data/volcanoes.csv` and rebuilt by
  `tools/build_volcanoes.py`. In Italy: Etna and Stromboli. Vesuvius (last
  eruption 1944) is not on it: 543 `type` 0 detections within 8 km of its
  summit, 369 of them in July 2017 and August 2025. A rule around the
  cells the archives label `type` 1 was not chosen for that reason: FIRMS
  labelled 4 Vesuvius detections `type` 1, and the 2012-2025 mask has a
  `type` 1 cell there.
- `VOLCANO_RADIUS_KM` = 8 km, measured on Etna, 2012-2025: 80 % of Italy's
  `type` 0 detections fall in June-September; within 8 km of Etna's summit
  33 % do (157 of 473), and every 1-km ring from 3 to 9 km stays at or
  below 45 %; from 10 to 15 km it is 75-92 %, the fire season. The 2025 lava
  flow reaches 5.2 km. The cost: 157 June-September detections in 14 years
  within 8 km that may include wildfires. Stromboli (about 3 km across) is
  inside the radius whole.
- `classify_burning(..., volcano_km=VOLCANO_RADIUS_KM)` says `volcanic`
  when at least half of an event's hotspots are near an active volcano,
  whatever the land: the Etna event of 16-21 February 2025 (25 hotspots)
  was `wildfire, natural vegetation 86%`, and is now `volcanic: 100% of
  the hotspots near an active volcano (Etna, 3.3 km from the summit)`.
- `bulletin_facts(..., volcano_km=VOLCANO_RADIUS_KM)`: a `volcano` fact
  (`name`, `distance_km`, `share_of_event`, `source`) and a caveat «near an
  active volcano»; `facts.area` (and so `note_facts`): `volcano`, the
  detections left out as near one, with a note, and `note_text` says it.

### Changed

- **`BurningRules` defaults**, fitted on the EFFIS burnt areas of Italy
  2016-2020 and scored on 2021-2025 (#17): `natural_share` 0.5 → 0.6,
  `crop_share` 0.7 → 0.4, `crop_natural_max` 0.15 → 1.0 (no limit of its
  own). On the 1,196 burnt areas of 2021-2025 that VIIRS saw (at least
  90 % natural or 90 % agricultural by CORINE), `wildfire` on natural land
  goes from precision 94.1 % / recall 98.7 % to 94.5 % / 98.5 %, a crop
  kind on cropland from 75.0 % / 3.4 % (3 of 88) to 62.5 % / 28.4 % (25 of
  88). WorldCover reads 49 % of those agricultural perimeters as grassland
  and 24 % as trees, so grassland stays natural: counting it as crop lost
  16 points of wildfire recall on 2021-2025.
- `land_kind` (so `classify_burning` and `trust`) tries built-up or bare
  ground before cropland: with a crop rule that asks for 40 %, land 60 %
  built-up and 40 % cropland stays `other`, as before.
- `benchmarks/results.json` (`python -m benchmarks.run --record`): Sindia
  2021, Pietraperzia 2023 and Aragona 2024, EFFIS fires on at least 90 %
  agricultural land, go from `mixed` to `crop_burning`; with the volcanic
  rule, 39 of 41 checks pass. No other value changes.
- `docs/landcover_italy.py`: Italy 2025 with the new rules, 300 events at
  random (with the volcanic rule): wildfire 39 % (48 %), crop burning 42 %
  (15 %), mixed 6 % (25 %), other 12 % (12 %); it now also describes the
  `other` events.
- The default near-real-time source of `firms area`, `area_digest` and the
  demo page (`FIRMS_UI_NRT_SOURCE`) is `VIIRS_NOAA20_NRT`, no longer
  `VIIRS_SNPP_NRT`: FIRMS's data availability gave 2026-11-02 as the last
  day of `VIIRS_SNPP_NRT` on 2026-12-03, while NOAA-20 ran to that day, and
  the missing-data table listed none of the days in between.
- The bulletin prompt says how to read `direction` (where the fire is,
  seen from the place) and that a share may be written as a percentage.
  On 8 events, Opus 5.5 at medium effort got 5 of 40 directions wrong
  before, 0 of 41 after.
- README: FIRMS counts two transactions per day asked, whatever the box (a
  5-day request costs 10; `map_key_status` costs none); the `*_SP` sources
  carry `type`; a country's static mask leaves the rows of the other
  countries of the box untyped (over `6,36,19,47.6`, 40 of the 56 NOAA-20
  rows of 5 days left without `type` were in Algeria, Tunisia, Croatia and
  Bosnia); the traps table records the check of 2026-12-03.
- **Nothing in the library reads the clock** ([#49]). A default that meant
  "last year" now needs the day it is said on, as a keyword-only `today`
  (`now` for `sync`), else `ValueError` saying so; passing `last_year` (or
  `until`) still needs neither:
  - `last_archive_year(today)`: `today` is required (it was optional);
  - `fetch_static_mask(..., today=None)`, `season_anomaly(..., today=None)`
    (the series still ends at `year` if that is later), `latest_archive(...,
    until=None, today=None)`;
  - `answers.fire_history`, `answers.season_digest`, and `answers.area_digest`
    and `answers.trust_at` when given `mask_country`. `fires_in_area`,
    `event_facts`, `archive_digest` and `export_geojson` need no date and
    are unchanged;
  - `sync(..., now=None)`: the archives up to the year before `now`, and
    `sync.json`'s `synced` is `now` (ISO 8601), or `null` when not given
    (it was the clock, and the field was a `str`).
  The `firms` command line reads the clock and passes it, so its commands
  behave as before; so does the demo API.
- **The MAP_KEY never leaves in a message** ([#49]). The errors of
  `fetch_area` (and `fetch_area_range`), `map_key_status` and
  `data_availability` are the same exceptions, with `***` in place of the
  key in their text and in their request's URL (the `httpx.Request` is
  changed in place). Importing `firms_client` adds a `RedactingFilter` to
  the `httpx` logger, whose INFO line for each request carried the area
  URL, key included. `firms` prints its errors through `redact()`.
- The library depends on `limen-common[http]>=0.1.1,<0.2` (its only
  dependency is `httpx`, already the core's). `make test-core` passes with
  it as a core dependency. ([#50])
- Retries are `limen_common.http.RetryPolicy` ([#50]), still opt-in and
  applied by the same loop to every fetch, streamed downloads included.
  Same statuses retried (429, 500, 502, 503, 504) and transport errors, same
  backoff (from 1 s, doubling, at most 30 s), same `Retry-After` in seconds.
  **The default is 3 retries, so 4 tries** (0.12: `attempts=3`, 3 tries):
  `retry=RetryPolicy()` waits at most 1 + 2 + 4 = 7 s before its last try
  instead of 3 s. Every `retry=` takes any `limen_common.http.RetryPolicy`.
- The data directory follows `limen_common.data_dir` ([#50]):
  `FIRMS_CLIENT_DATA_DIR` first, then `FIRMS_DATA_DIR` (as before), then
  `$DATA_ROOT/firms-client` (as before), each from the environment or the
  `.env`; the fallback stays `~/.cache/firms-client` (or
  `$XDG_CACHE_HOME`), not limen-common's `./data/firms-client`, so a folder
  filled before keeps being read. **Precedence**: when both are set,
  `FIRMS_CLIENT_DATA_DIR` wins over `FIRMS_DATA_DIR`; nothing else moves.
  A removed current directory no longer breaks the `.env` lookup.
- `BBox` is `limen_common.BBox` ([#50]), a named tuple (`west`, `south`,
  `east`, `north`) equal to the plain tuple, so JSON and comparisons are
  unchanged. Functions take a `BBox` or a 4-tuple; `parse_bbox`,
  `FireEvent.bbox` and the box of a note return a `BBox`. The CLI's
  `--bbox` is checked by `BBox.of`: a box upside down (west > east, south >
  north) or out of range is now refused at once.
- `select(..., volcano_km=VOLCANO_RADIUS_KM)`: with `vegetation_only`, a
  row within 8 km of the summit of an active volcano is dropped whatever
  its `type` (`volcano_km=None` keeps it). VIIRS S-NPP, Italy 2025: 14,880
  fires → 14,805, 8,250 events → 8,228; MODIS unchanged (3,315).
- The static mask: `MaskRules.volcano_km` (default 8 km, applied when the
  mask is read, saved with it; a mask saved before reads the default), and
  a third verdict, `volcanic`, for a position near an active volcano whose
  own cell is not static. `CellVerdict` gains `volcano` and `describe()`;
  its history (`detections`, `fire_days`, `years`, `months`,
  `static_share`) is `None` for `volcanic`, which is not learnt. `trust()`
  and `cell_stats()` give the volcano as the reason.
- `docs/evaluate_mask.py`, Italy 2025, before → after: recall 99.3 %
  (5,773 → 5,775 of 5,816), right type 97.1 % (unchanged), precision 91.6 %
  → 91.2 %, type 0 masked 3.0 % → 3.2 % (530 → 556). The difference is the
  29 rows of the volcanic rule, now shown apart: FIRMS types 26 of them 0,
  all on Etna (13 in February 2025, the lava flow); on the learnt cells
  precision is 91.6 %, as before. Static detections kept by `select()` with
  the mask: 42 → 40.
- Benchmark: the two Etna checks pass (share kept 0.436 → 0, 0.149 → 0):
  36 of 41. `results.json` re-recorded with `python -m benchmarks.run
  --record`; `faithful.json` facts regenerated (`volcano: null` added).
- `firms_client.static_model` (#13): the probability that a VIIRS detection
  is a static source (industry, flare, offshore), for places the static
  mask has no history of. `static_model()` → `StaticModel` with
  `probabilities(rows, *, history=(), mask=None)` (`None` for MODIS rows)
  and `label(rows, *, history, mask, threshold, overwrite, spare_frp_mw)`
  (`type` 2 from the threshold, default 0.5, then `select()` drops it);
  `static_features()`, `StaticFeatures`, `STATIC_FEATURES`. Features: FRP,
  I4 brightness, I4 - I5, day/night, scan, track, the fire-days of the
  0.01° cell and of its neighbours before the row's day, the distance to
  the nearest static cell of a mask. Gradient-boosted trees (scikit-learn
  `HistGradientBoostingClassifier`, 120 trees) trained on Italy and Spain
  2013-2022, `type` 2-3 against `type` 0, volcanoes (`type` 1) left out;
  shipped as `data/static_model.json` (58 KB) with its model card
  (`data/static_model.md`), evaluated in pure Python: no new dependency and
  no extra. Tested on Greece and Portugal 2024-2025: with no archive year
  it finds 86.6% of the static detections at 88.1% precision, where the
  mask finds none; with 1 to 13 years it matches the mask (pooled static F1
  0.931 against 0.930 at one year, 0.907 against 0.904 with all years).
- `tools/train_static_model.py`: trains the model, checks the exported trees
  against scikit-learn (max difference 2.1e-07), measures it against the
  mask and writes the model card and `tools/static_model_results.json`.
  Its dependencies (numpy, scikit-learn) are the `ml` dependency group,
  never installed with the package.
- `build_training_set(rows, *, grid, start, end, bbox | cells, mask, missing, land)`
  (#12): a gridded daily table, one row per cell per day, with `cell_id`,
  `lat`, `lon`, `date`, `fire`, `detections`, `frp_mw_sum`, `observed`, and
  the `classify_burning` kind of the fire's event when a land cover is
  given. It builds the table and trains nothing. A cell-day is `observed`
  when the day is in the product's record (`FIRST_DAY`: VIIRS S-NPP from
  2012-01-20), the missing-data table of FIRMS does not list it, and the
  product passes over the latitude every day (VIIRS everywhere, MODIS from
  32.2°); otherwise `fire`, `detections` and `frp_mw_sum` are `None`, never
  0. Clouds are not known. Detections at the static sources of the mask
  are dropped, the `persistent` ones typed 0 included.
- `write_training_csv(table, out)` -> `TrainingBalance` (fire, no fire, not
  observed): the table streamed to CSV with the standard library, no new
  dependency. `day_observed`, `grid_cells(grid, bbox)`, `footprint(rows,
  grid)` (the cells an archive covers), `TRAINING_COLUMNS`.
- `firms training-set COUNTRY FIRST [LAST] [--size-km 10] [--bbox] [--mask]
  [--land] [--out FILE]`: the same from a shell; it always reads the
  missing-data table.
- `docs/training_set_italy.py`: Italy, VIIRS S-NPP 2012-2025, 10 km cells:
  2,932 cells (the archive's footprint) × 5,114 days = 14,994,248 rows,
  151 MB gzipped, built in 195 s. Fire 106,420 (0.71 %), no fire
  14,729,500 (98.2 %), not observed 158,328 (1.06 %: 19 days before the
  first VIIRS day, 35 days with no S-NPP data). No archive detection falls
  on a day the missing-data table lists.
- README: a recipe for the table and for joining ERA5 and NDVI (the user's,
  with pandas and xarray). The roadmap marks training sets shipped.
- `download_worldcover(bbox, directory=None, *, year=2021, client=None,
  retry=None)` -> `InitReport`: the whole ESA WorldCover tiles over a box
  into `worldcover/` of the data directory, the WorldCover half of `init`
  alone. Streamed to `.part` and renamed, a tile already there skipped, a
  tile of open sea (HTTP 404) listed in `missing` and not an error, a
  failed tile recorded and the rest goes on. No `rasterio` needed.
  `WorldCover.local(directory)` reads the tiles. Over Italy (6,35,19,48):
  23 tiles, 1.3 GB, 232 s; a second run 1 s.
- `classify_burning_async(event, land, rules=None, *, sample, radius_m)`:
  `classify_burning` in a worker thread (`asyncio.to_thread`), so async
  code does not block its loop on WorldCover reads.
- `WorldCover` reads one position at a time under a lock, so one instance
  may be shared by threads (`asyncio.gather` of `classify_burning_async`):
  a GDAL dataset is not safe across threads.
- `area_digest(..., land_cover=True)` classifies its events with
  `classify_burning_async`, off the event loop.
- `docs/landcover_italy.py` reads the tiles of the data directory when there
  are some (`bucket` as fifth argument forces the bucket). Its 400 events
  of Italy 2025 took 2 s on the downloaded tiles and 36-42 s from the
  bucket (2026-12-03), with the same 400 verdicts. `GDAL_CACHEMAX` from
  16 MB to 1 GB made no measurable difference. A faster mode was measured
  and not added: `sample=1` changes 26 of the 400 verdicts, the event's
  centre alone at 95 m changes 63, for a few seconds saved.

### Deprecated

- `firms_client.RetryPolicy` (and `firms_client.retry.RetryPolicy`): it is
  now `limen_common.http.RetryPolicy` under its old name, with a
  `DeprecationWarning`; it still takes `attempts=` (tries in all, mapped to
  `retries = attempts - 1`), `transport_errors=False` (honoured) and
  `.delay(attempt, retry_after)`. It goes in 0.14: use
  `limen_common.http.RetryPolicy(retries=...)`. ([#50])

[#49]: https://github.com/agent-engineering-studio/firms-client/issues/49
[#50]: https://github.com/agent-engineering-studio/firms-client/issues/50

### Fixed

- `check_grounding` no longer rejects a share written as a percentage
  (0.463 as "46%" or "46,3%"): every one of the 46 problems it found in 24
  first drafts of Opus 5.5 was that, and 13 of 24 bulletins cost a second
  request for nothing. Rounding is half-up too ("29%" for 0.285).
- `check_grounding` reads times as "11.23", dates as "22.07.2025", years as
  "'25" and thousands with a no-break space, and accepts them only when
  they are those of the facts; negative numbers ("-0,4", "−0.4") are
  checked, with the sign free, instead of skipped; a place named in
  `season.of` is in the facts.
The library reads no clock, keeps the MAP_KEY out of every message, and
stands on [limen-common](https://github.com/agent-engineering-studio/limen-common)
for its retry policy, data folder, box and reliability. ([#49], [#50])

## [0.12.0] - 2026-11-29

The library handles data only: a tool server for assistants lives in another
package and calls the functions below, one call per tool.

### Removed

- **The MCP server**: `firms_client.mcp_server` (`build_server`, `main`,
  `GUIDE`, the `firms://guide` and `firms://attribution` resources), the
  `firms-mcp` console script, the `mcp` extra (and its only dependency,
  `mcp`), the `mcp` service and profile of `compose.yaml`, `FIRMS_MCP_PORT`,
  the MCP line of `make up`, and the MCP sections of the README, the site,
  the roadmap, `llms.txt`, the skill and `publiccode.yml`. `make up` now
  starts the page and the notebooks.

### Added

- `firms_client.answers`: what the server's tools did, as typed public
  functions returning JSON-ready dicts, under the tools' names:
  `fire_history`, `archive_digest`, `area_digest`, `export_geojson`,
  `fires_in_area`, `event_facts`, `trust_at`, `detection_odds`,
  `check_answer`, and `season_digest` (the `season_anomaly` tool: that name
  stays the one of `firms_client.anomaly`). Around them: `answer_client()`
  (the HTTP client the tools used, 120 s timeout), `require_map_key()` (the
  MAP_KEY from `FIRMS_MAP_KEY`, or a `FirmsError` saying how to get one),
  `parse_bbox()`, `failure_message()` and `ANTICIPATED` (the errors whose
  message is meant for the asker, as the server passed them on),
  `export_directory()` and `ENV_EXPORT_DIR`, the `Product` and `Source`
  types. All exported from `firms_client` too. No new dependency: the land
  cover still needs the `landcover` extra.
- `ANSWER_RULES`: the server's instructions, for whoever builds an assistant
  or a tool server on these functions.

### Changed

- `area_digest(client, bbox, *, map_key=None, …)`: the key is a keyword and
  defaults to `require_map_key()` (it was `area_digest(client, map_key,
  bbox)` in `mcp_server`). `event_facts(places=None)` is accepted.

## [0.11.0] - 2026-11-28

### Added

- `total_frp(hotspots, *, include_untyped=False)` → `FrpTotal` (`total_mw`,
  `detections`) or `None`: the summed fire radiative power of the
  vegetation-fire detections that have one. `None` when none has it: not
  measured, never 0. Tested against the sum Limen computed in SQL inside an
  EFFIS perimeter; the perimeter and the area stay with the caller.
- A note on what FIRMS saw in an area and a window, for whoever acts on a
  trigger (`firms_client.note`). `note_facts(rows, area, *, start, end,
  product, satellite, missing, nrt, mask, land, sources, area_ha)` composes
  the facts of the area (a box or a polygon of plain coordinates), the
  reliability of the place of the largest events, how often FIRMS sees a
  fire of that size, and the days of the window the satellite had **no
  data** (`missing_days()`): `verdict` is `fires_seen`, `no_fire_seen` or
  `not_measured`, never «no fire». `note_text(facts, lang)` words them by
  code, in English or Italian. `write_note(facts, writer=None, *, lang,
  retries)` → `Note`: a writer's text is checked by `check_note` (a number
  not in the facts, or the days with no data left out, is rejected) and
  replaced by the code's sentence if it still strays.
- The page of a Comune says where each season stands against the others:
  «Il 2023 è al 3° posto su 14 anni per giorni con incendi». `/api/history`
  gives `rank`, `of` and `median_others` for each year (null with one year
  alone).
- `make init` (every extra, the Italian archives and the mask), `make data`
  (what is new) and `make docker` (build and run the page in the foreground).

### Changed

- Default ports of the containers, so that they clash with no other library
  of the studio: the notebooks on 8883 (was 8890), the MCP server on 8770
  (was 8769). The page stays on 3005. `FIRMS_NOTEBOOK_PORT` and
  `FIRMS_MCP_PORT` still set them.

## [0.10.0] - 2026-11-28

### Added

What an application with its own HTTP layer and database still computed by
hand, as pure functions of the core (no new dependency). Each is tested
against the code it replaces in Limen, frozen in `tests/limen_frozen.py`.

- `read_csv(text, *, mask, vegetation_only, min_confidence,
  min_confidence_pct, min_frp_mw)` → `CsvReading` (`hotspots`, `rows`,
  `malformed`, `dropped`): parse, label with the static mask, select, and
  the count of the rows not kept.
- `area_error(status_code, text)`: why an answer of the area API is not
  data, or `None`; `fetch_area` uses it.
- `ArchiveProduct.sp_source` (`MODIS_SP`, `VIIRS_SNPP_SP`),
  `archive_product_of(filename)`, `last_archive_year(today=None)`,
  `archive_years_complete(wanted, found)`, and `archive_years(...,
  first=)`.
- `static_mask_from_archives({year: text}, *, country, product, rules)` and
  `static_mask_filename(country, first, last, product)`.
- `WorldCover.local(directory=None, *, year=2021)`: the local tiles and
  never the bucket; `None` when there is none.
- `LaeaGrid.anchored(cell, south_west, *, size_m)` and
  `LaeaGrid.misplaced(centres)`: a grid stored elsewhere, rebuilt from one
  cell and checked on a sample.
- `worldcover_path`, `WORLDCOVER_DIR`, `ARCHIVE_BASE` and `AREA_API_BASE`
  are public names of the package (they were importable from its modules).

### Fixed

- The page: «1 rilevazione» / «1 detection» in the singular, and no empty
  «Che cosa era caldo» line when nothing was seen.
- Screenshots of the page in the README and in `publiccode.yml`.

## [0.9.0] - 2026-11-26

### Added

- The page of a Comune, with Docker (`compose.yaml`, `Dockerfile`,
  `demo/api.py`, `demo/web`): the fires of the last days (with a MAP_KEY) and
  of each archive year in an area, the largest of them and what land burnt,
  how far to trust a detection at a point, «Non è un'allerta» always in view.
  Bootstrap Italia and Leaflet from npm, Italian and English, configured from
  `.env` and the URL, embeddable in an iframe. Without a key it shows the
  archives only, and says so. Ports on 127.0.0.1; the MAP_KEY only from
  `.env` or a mounted file, never in an image, a log or an answer (tested).
- Containers for the notebooks (JupyterLab, profile `notebook`), the MCP
  server over HTTP (profile `mcp`) and the command line (profile `tools`).
- `firms-mcp --http PORT --host HOST`: the MCP server over streamable HTTP.
- Four notebooks (#21): a national fire history, one season against the
  others, how much to trust a detection, per-cell features for a model.
  `make notebooks`; `make notebooks-offline` runs the two that need no
  network, in CI.
- CI builds and starts the Docker stack and checks the API and the page.
- `docs/riuso.md`: installing the page for a Comune.

## [0.8.0] - 2026-11-26

### Added

- Answers as data (`firms_client.facts`): `area`, `place`, `event` and
  `seen` return JSON-ready dicts with every number next to its window,
  product, sources, licence (NASA FIRMS; ESA WorldCover CC BY 4.0 when the
  land was read) and notes. Nothing read is `measured: false` with null
  counts, never 0.
- `check_text(text, facts, lang=, question=)` (`firms_client.check`): the
  numbers of a text, English or Italian, that no figure of the facts gives.
- MCP: `fires_in_area`, `event_facts`, `trust_at`, `detection_odds`,
  `check_answer`, and `area_digest(..., land_cover=True)` (#19).
- `benchmarks/faithful.json` and `python -m benchmarks.faithful score
  --check` in CI (`make faithful`): nine questions on the benchmark crops,
  a faithful and a faulty hand answer each.
- The site publishes `llms-full.txt` (llms.txt, README and skill); the
  skill `skills/firms-client/SKILL.md` carries the traps.

## [0.7.0] - 2026-11-25

### Added

- Per-cell statistics (`firms_client.cells`): `cell_stats(hotspots, grid,
  cells=, mask=, land=)` gives, for each cell, the fire-days (`type` 0,
  distinct days), fire-days per km², the WorldCover cropland and natural
  share under the fire-days, the distance from the nearest static source and
  `trust` at the centre. `None` is not measured, never 0: a cell on a static
  source of the mask is not measured. Grids: `LaeaGrid` (ETRS89-LAEA,
  EPSG:3035; the default origin is the EEA 1 km reference grid, with
  `code()`), `DegreeGrid`, or any `Grid`; `laea()` and `laea_inverse()`,
  checked on the IOGP worked example, with no new dependency.
  `firms cells COUNTRY FIRST [LAST] [--mask] [--land]`.
- Benchmark: ten `cells` checks on the EFFIS perimeters. The cropland share
  under the fire-days separates the agricultural fires (0.58-0.86) from the
  wildfires (0-0.004), where `classify_burning` called three of four
  agricultural fires `mixed`. 34 of 41 checks pass in all.
- `init(directory=None, *, country, years, bbox=None, products=, client=None,
  retry=None)` -> `InitReport`, and `firms init COUNTRY [--years] [--bbox]`:
  download once what working offline needs, the yearly archives and the
  whole WorldCover tiles over a box (Italy: 23 tiles, 1.3 GB), with no
  rasterio. Idempotent and resumable: files there are skipped, downloads go
  to `.part`, a failed file is recorded and the rest goes on. It takes the
  caller's client and retries nothing unless asked. `worldcover_tiles`,
  `download_worldcover_tile`.

### Changed

- The data directory is `$DATA_ROOT/firms-client`: `DATA_ROOT` is the data
  root shared by the agent-engineering-studio libraries, read from the
  environment or `.env` (`ENV_DATA_ROOT`). `FIRMS_DATA_DIR` still overrides
  it, for compatibility, but is no longer in `.env.example`; with neither,
  `~/.cache/firms-client` as before.

## [0.6.0] - 2026-11-25

### Added

- How far to trust FIRMS (`firms_client.reliability`), an estimate declared
  as such. `seen(area_ha)`: how often VIIRS S-NPP saw a fire of that size,
  measured on 10,290 EFFIS burnt areas of Italy, shipped as `data/detection.json` and built by
  `tools/build_detection.py`. `trust(lat, lon, mask=, land=)`: whether a
  detection at a place can be read as a vegetation fire, from the static
  mask and the land cover, with its reasons; with nothing known, not
  measured (`None`). `firms trust LAT LON`.
- `sync()` and `firms sync COUNTRY [--worldcover BBOX]`: download now what
  the library reads lazily (archives, static mask, a local WorldCover copy),
  for servers and offline use; idempotent, with a `sync.json` manifest.
  `save_worldcover`, `WorldCover.synced()`.
- `land_kind`: the land rule `classify_burning` and `trust` share;
  `StaticMask.verdict_at(latitude, longitude)`.
- Benchmark: eight `trust` checks (steelworks, lava, sea, natural land),
  25 of 31 pass in all.

- The service's contract and freshness (`firms_client.service`):
  `missing_days()`, the days each satellite has no data in FIRMS, from the
  service's own table (VIIRS S-NPP: 27 July-10 August 2022, stretches of
  2024 and 2026); `latest_archive()`; `map_key_status()` and
  `data_availability()` with a MAP_KEY; `check_columns()`; `is_map_key()`.
  `firms status COUNTRY`. A weekly live CI job (`make live`), with the
  `FIRMS_MAP_KEY` secret for the key's checks.
- One data directory from `.env`: `FIRMS_DATA_DIR` and `FIRMS_MAP_KEY` are
  read from the environment, else from the `.env` of the current directory
  (`env_file_value`, `map_key_from_env`). `.env.example` lists every setting.
- `area_url(..., base=)`: the area API's root, for a proxy or a mirror.

### Changed

- `seen()` leaves out the fires on days with no S-NPP data (401 of 10,290,
  counted as `no_data`): 2022-2025 shares rise to 58 % at 30-100 ha, 76 % at
  100-300 and 87 % at 300-1,000.

### Fixed

- `WorldCover.close()` from another thread than the one that read (the
  `asyncio.to_thread` the docs recommend) raised `EnvError`.

### Added (phases 0 and 1)

- A benchmark of known cases (`benchmarks/`): 23 checks, each with a source
  independent of FIRMS. Two wildfires (Montiferru 2021, Palermo 2023), a
  steelworks (Taranto), a lava flow (Etna, February 2025), the open sea, the
  2017 and 2021 seasons (EFFIS), and ten EFFIS burnt areas, 90 % agricultural
  or 90 % natural land, picked by a rule written before scoring. Offline on
  crops of the open sources (FIRMS archives, EFFIS perimeters, WorldCover
  around the detections), scored in CI with `--check` (`make bench`;
  `make bench-data` downloads and crops them again). 17 of 23 pass: the Etna
  lava flow (#15); `classify_burning` gets 1 of 4 fires on cropland right
  and calls 3 `mixed` (#17), while it gets 5 of 5 wildfires right; and an
  876 ha fire at Polizzi Generosa with no VIIRS detection at all.
- `publiccode.yml`, checked in CI by the official Developers Italia parser,
  and `docs/riuso.md` for a public body (in Italian). The figures of the
  site also as PNG, for the catalogue.
- The API reference, generated from the docstrings with `pdoc` and published
  with the site at `/api/` (never committed); linked from the home page, the
  roadmap and `llms.txt` (#22).
- `make help`, `test-core`, `docs` and `clean`. `make docs` builds the site
  exactly as the Pages workflow does.
- CI: a job on the core alone, without the extras (#23); a job that builds
  the site.
- A test that the package imports no other library of Limen, and one that
  every name in `__all__` appears in `llms.txt`.

### Fixed

- Without the extras, the pure tests of bulletins and land cover were
  skipped with the tests of `ClaudeWriter` and `WorldCover`: those moved to
  `test_bulletin_claude.py` and `test_worldcover.py`, and the core now runs
  88 tests instead of 67.
- `llms.txt` was missing 24 public names.

## [0.5.0] - 2026-11-04

### Added

- Crop burning or wildfire, by land cover: `classify_burning` (`wildfire`,
  `crop_burning`, `cropland_fire`, `other`, `mixed`, `unknown`, with the
  reason), `event_land_cover`, `BurningRules`, `BurningVerdict`, and
  `WorldCover` (extra `firms-client[landcover]`, `rasterio>=1.4`): ESA
  WorldCover 10 m read in place with HTTP range requests, or from a local
  copy. `docs/landcover_italy.py` describes a country's year.
- `bulletin_facts(..., burning=...)`: the land under the event goes into
  the bulletin facts, with a caveat.

## [0.4.0] - 2026-11-04

### Added

- Grounded alert bulletins: `bulletin_facts` (event, nearest places from
  your gazetteer with distance and direction, static-source verdict, season
  anomaly, caveats), `draft_bulletin` (structured output, one retry with
  the problems), `check_grounding` (every number a fact or a rounded fact,
  every place in the facts), `Bulletin` (always a draft), `Place`,
  `nearest_places`, and `ClaudeWriter` (extra `firms-client[claude]`,
  `anthropic>=2.4`: Claude Opus 5.5, `fallbacks="default"`).
- Static-source mask for rows without `type` (the area API):
  `build_static_mask`, `fetch_static_mask` (built from a country's archives
  once, cached as JSON in the data directory), `StaticMask.label` /
  `verdict` / `save` / `load`, `MaskRules`, `CellVerdict`. Two rules,
  `labelled` (FIRMS type 1-3 majority) and `persistent` (30 fire-days, 6
  years, 8 months). On Italy 2025 with `type` hidden, trained on 2012-2024:
  99.3% of static detections caught, 3.0% of type-0 detections masked
  (`docs/evaluate_mask.py`).
- `anomaly` and `season_anomaly` (`Anomaly`): a year or month against the
  other archive years, with rank, percentile and robust z-score.
- `firms anomaly COUNTRY YEAR [--month] [--bbox]`, `firms area --mask COUNTRY`.
- MCP: `season_anomaly` tool; `area_digest(mask_country=…)` applies the mask
  and says so in its caveats.

- `firms-mcp`, an MCP server (extra `firms-client[mcp]`, `mcp>=2.3`):
  `fire_history`, `archive_digest`, `area_digest`, `export_geojson`, and the
  `firms://guide` and `firms://attribution` resources. Tools answer with
  digests, never raw rows; the MAP_KEY stays in the server's environment;
  exports are written only inside `FIRMS_EXPORT_DIR`; anticipated errors
  reach the model with their message. `import firms_client` still imports
  only `httpx` (tested).
- `within`: the hotspots inside a bbox.

- `cluster` and `FireEvent`: hotspots within `radius_m` and `gap_days` of
  each other, linked into events (single linkage on a grid index, pure
  Python), with dates, bbox, centroid, peak and total FRP and overpasses;
  `distance_m`.
- `summarize`: a deterministic, JSON-ready digest of a few kilobytes
  (counts by type, month and day/night, kept fires, largest events, the
  cells hot on the most days, caveats, NASA `ATTRIBUTION`), for people and
  for LLM prompts. `firms … --format json` prints it.
- README: lava flows outside the volcano mask are `type` 0 (Etna, February
  2025).
- `firms` command line: `firms archive COUNTRY YEAR`, `firms area --bbox …`,
  with `--fires`, `--min-frp` and `--format csv | geojson | summary`; the
  MAP_KEY from `--key` or `FIRMS_MAP_KEY`; retries on.
- `RetryPolicy` and a `retry=` argument on every fetch: opt-in retries on
  429, 5xx and transport errors, exponential backoff, `Retry-After`.
- `fetch_area_range` and `area_windows`: any date range, in 5-day requests.
- `SP_SOURCES` (the standard-processing area sources) and `MAX_AREA_DAYS`.
- `Hotspot.brightness_t5_k`, `scan_km`, `track_km` and `version`: the rest
  of the CSV, optional, for analysis and models.
- `to_geojson` and `to_csv` (`CSV_COLUMNS`).
- GitHub Pages site in `docs/` (home, roadmap with the planned AI features,
  `llms.txt`), published by `.github/workflows/pages.yml`, at
  https://agentengineering.it/firms-client/.

### Changed

- `area_url` (and so `fetch_area`) raises `ValueError` for `days` outside
  1-5, instead of sending a request FIRMS refuses.

### Fixed

- The docs said `on_date` ends the area API window; FIRMS starts it there
  (`DATE .. DATE + days - 1`).

## [0.2.0] - 2026-11-03

### Added

- Yearly archives are saved in a persistent data directory and read from
  disk afterwards: `download_archive`, `default_directory` (`FIRMS_DATA_DIR`,
  else `$XDG_CACHE_HOME/firms-client` or `~/.cache/firms-client`) and a
  `directory` argument on `fetch_archive` / `fetch_archive_csv`. Downloads
  are streamed to a `.part` file and renamed when complete; a year not
  published is not remembered. Same convention as egms-client.
- `archive_filename`.
- README rewritten with diagrams, charts drawn from the real 2025 Italian
  archives (`docs/make_images.py`), recipes and an API overview.

## [0.1.0] - 2026-11-03

### Added

- Open per-country yearly archives (`fetch_archive`, `archive_url`,
  `ARCHIVE_PRODUCTS`: MODIS from 2000, VIIRS S-NPP from 2012); a year not
  published is `None`.
- Area API with a MAP_KEY (`fetch_area`, `area_url`); a bad key or source
  raises `FirmsError`.
- `parse_csv`, `Hotspot` with the detection `type`, `confidence_level` for
  both encodings, and `select` (vegetation fires, confidence, FRP).
- Extracted from Limen (`src/limen/integrations/firms/` at 9b977bb) and
  relicensed under Apache-2.0 by its sole author.
