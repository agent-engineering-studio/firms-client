# Static-source model card

`static_model.json`: the probability that a VIIRS detection is a static
source (industry, gas flare, offshore platform) rather than a vegetation
fire. Read by `firms_client.static_model`, in pure Python. Built by
`tools/train_static_model.py`; every number below comes from it.

## Data

- Product: VIIRS S-NPP 375 m, FIRMS yearly country archives (standard
  processing, with the `type` column). Open, no key.
- Training: Italy, Spain, target years 2013-2022, each with 0, 1, 2, 3, 5 and all earlier years
  (from 2012) as history: 2,108,427 rows.
- Threshold: 0.5, the best static F1 on Italy, Spain 2023
  (a year the trees did not see).
- Test: Greece, Portugal, 2024, 2025: countries and years never seen.
- Labels: FIRMS `type` 2 (static land source) and 3 (offshore) are 1,
  `type` 0 (presumed vegetation) is 0. `type` 1 (active volcano) is left
  out of training and test: a short known list, and Etna's lava would
  teach the model a fire-like static source. Volcano rows still count in
  the history. The model outputs one static class: `label()` writes `type` 2.

## Features

`frp_mw`, `brightness_k` (I4), `bt_diff_k` (I4 - I5), `day` (1/0), `scan_km`,
`track_km`, `fire_days_cell` and `fire_days_near` (distinct days with a
detection in the 0.01° cell, and in it with its 8 neighbours, before the
row's day: from the history and the earlier days of the rows scored),
`static_km` (distance to the nearest cell of the static mask built from
the same history; missing with no history). No position: the model must
not learn where Italian steelworks are.

## Model

scikit-learn `HistGradientBoostingClassifier`, `max_iter=120`, `learning_rate=0.1`, `max_leaf_nodes=15`, `min_samples_leaf=100`, `l2_regularization=1.0`, `early_stopping=False`: 120 trees, exported to JSON (max difference from
scikit-learn's probability on a validation sample: 2.1e-07).

## Metrics: Greece and Portugal, 2024 and 2025 pooled

N is the years of archive before the test year given to both the mask
(built from them) and the model (fire-days, `static_km`). `all` is 2012
to the year before. Static = FIRMS type 2-3, vegetation = type 0.

| N | method | static precision | static recall | vegetation precision | vegetation recall |
|---|---|---:|---:|---:|---:|
| 0 | mask | - | 0.0% | 95.3% | 100.0% |
| 0 | model | 88.1% | 86.6% | 99.4% | 99.4% |
| 0 | mask or model | 88.1% | 86.6% | 99.4% | 99.4% |
| 1 | mask | 90.1% | 96.2% | 99.8% | 99.5% |
| 1 | model | 91.3% | 95.0% | 99.8% | 99.6% |
| 1 | mask or model | 89.9% | 96.5% | 99.8% | 99.5% |
| 2 | mask | 90.2% | 94.9% | 99.8% | 99.5% |
| 2 | model | 91.0% | 95.0% | 99.8% | 99.5% |
| 2 | mask or model | 90.1% | 95.5% | 99.8% | 99.5% |
| 3 | mask | 90.3% | 94.2% | 99.7% | 99.5% |
| 3 | model | 91.1% | 95.2% | 99.8% | 99.6% |
| 3 | mask or model | 90.2% | 95.3% | 99.8% | 99.5% |
| 5 | mask | 88.9% | 94.2% | 99.7% | 99.4% |
| 5 | model | 89.5% | 95.0% | 99.8% | 99.5% |
| 5 | mask or model | 88.5% | 95.2% | 99.8% | 99.4% |
| 8 | mask | 84.8% | 96.6% | 99.8% | 99.2% |
| 8 | model | 85.0% | 97.1% | 99.9% | 99.2% |
| 8 | mask or model | 84.3% | 97.6% | 99.9% | 99.1% |
| all | mask | 84.5% | 97.3% | 99.9% | 99.1% |
| all | model | 84.6% | 97.8% | 99.9% | 99.1% |
| all | mask or model | 83.8% | 98.0% | 99.9% | 99.1% |

Static F1, mask against model:

- N = 0: 0.000 against 0.873
- N = 1: 0.930 against 0.931
- N = 2: 0.925 against 0.930
- N = 3: 0.922 against 0.931
- N = 5: 0.914 against 0.922
- N = 8: 0.903 against 0.906
- N = all: 0.904 against 0.907

Per country and year: `tools/static_model_results.json`.

## Limits

- VIIRS S-NPP only; NOAA-20/21 rows are scored the same way (same
  instrument) but were not in training; MODIS rows get no probability.
- Trained on two Mediterranean countries; tested on two more.
- The fire-days use the earlier days of the rows scored: a live system
  must pass the rows of the days before as `history`. The mask is built
  from archive years only: at N = 0 it has nothing, the model has the
  current year's fire-days and the pixel.
