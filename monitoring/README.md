# Monitoring (Phase 6)

Part A: is the prediction API healthy right now? Part B (below): is the model still right? Part A uses three pieces, all
configured from files in this folder (nothing to click, nothing lost):

```
API  ── GET /metrics ──►  Prometheus  ──►  Grafana dashboard   http://localhost:3000
(serving/metrics.py)      every 15 s,      "Taxi prediction API"
                          keeps history,
                          checks alerts ──► http://localhost:9090/alerts
```

| File | What it is |
|---|---|
| `../serving/metrics.py` | The numbers the API reports: requests by endpoint and status, answer time, predicted minutes, trip distance, model version (plus process memory/CPU) |
| `prometheus/prometheus.yml` | What Prometheus reads and how often (the API every 15 s) |
| `prometheus/alerts.yml` | 4 alerts: API down, server errors > 5 %, p95 answer time > 0.5 s, invalid requests > 20 % |
| `prometheus/alerts_test.yml` | Unit tests for the alerts (`promtool test rules`): each one fires when it should, and not when it shouldn't |
| `grafana/provisioning/` | Grafana's data source (Prometheus) and where to load dashboards from |
| `grafana/dashboards/taxi-api.json` | The dashboard, as code: 13 panels in 4 rows (right now / traffic and speed / what the model sees and says / process) |

## Run it

```powershell
docker compose up -d api prometheus grafana     # also starts MLflow + storage (the API needs the model)
.\.venv\Scripts\python infra\k8s\traffic.py --url http://localhost:8000 --path /predict --seconds 120
```

Then open http://localhost:3000 (no login needed to look) and http://localhost:9090/alerts.
Prometheus and Grafana listen on 127.0.0.1 only. Stop: `docker compose stop prometheus grafana`.

## The numbers, in words

| Panel | Question it answers |
|---|---|
| API | Can Prometheus reach the API at all? |
| Model live / Model version over time | Which registry version is answering, and when did it change? |
| Predictions / s, Requests by answer | How busy is it? How many 200 (ok), 422 (invalid input), 5xx (our error)? |
| Server errors, Invalid requests | What share of requests failed, and whose fault was it? |
| p95 answer time, Answer time of /predict | How long do the slowest 5 % (and 1 %) of users wait? |
| Average predicted trip, Predicted minutes, Trip distance | What does the model see and say? A big shift = the trips changed: an early hint of drift, before the real trip times are known (Part B checks properly) |
| Memory | Is the process growing towards its 1 GiB limit on Kubernetes? |

## What was measured (first run)

| Check | Result |
|---|---|
| `promtool check config` | valid; 4 rules loaded |
| `promtool test rules` | all pass; a copy with a broken rule (5 % -> 15 %) fails, so the tests guard the rules |
| Prometheus targets | `taxi-api` and `prometheus` up |
| Real outage | MLflow started slowly, so the API was missing for ~2 min: `TaxiApiDown` fired, then resolved by itself once the API was up |
| 2 min of traffic | ~806 predictions, ~16 deliberately invalid requests (zone 999) -> 0.8 % invalid; p95 44 ms; average prediction 14.4 min; memory ~250 MB |
| Dashboard | all 13 panels with data |

## Part B: is the model still right? (`src/monitor.py`, Evidently)

Prometheus watches the API live, but a healthy API can still give wrong answers: trips change
(season, roadworks, new habits) and the model doesn't know. Once a new month of trips arrives,
with the REAL durations, `src/monitor.py` compares it with the month the @production model was
checked on (its MLflow tag `test_month`):

| Check | How | Example |
|---|---|---|
| Data drift | Evidently, per column: Wasserstein distance for numbers, Jensen-Shannon for categories; a column drifted when its score >= 0.1 | trip distance, hour, weekday, pickup zone, drop-off zone |
| Real error | RMSE of the @production model on the new month vs on the reference month | 5.11 -> 6.00 min = +17 % |
| Decision | RETRAIN if >= 50 % of the 5 input columns drifted, OR the error is > 10 % worse | Part C acts on it |

Output: `reports/monitoring/<month>.html` (charts per column, error charts) and `<month>.json`,
both also logged to the MLflow experiment `taxi-monitoring` with the numbers (`drift_*`, `rmse`,
`error_increase`, `retrain`), so months can be compared there.

```powershell
docker compose up -d mlflow
docker compose run --rm --no-deps -w /opt/project --entrypoint /opt/ml-venv/bin/python airflow -m src.monitor --month 2025-01
```

It runs in the Airflow image (Linux), like the rest of the pipeline: XGBoost on Windows fails to read
models saved on Linux ("input stream corrupted", same version 3.4.1 on both; models saved on
Windows load fine). The report is ~4 MB: open the file from `reports/monitoring/` in a browser.

### First result: January 2025 vs April 2025 (model v5)

| | |
|---|---|
| Trips | 44,585 (April: 47,139) |
| RMSE | 4.09 min vs 5.11 in April: **20 % better** |
| Drift scores (inputs) | distance 0.089, hour 0.021, weekday 0.057, pickup zone 0.080, drop-off zone 0.060: none drifted |
| Trip duration (the real answer) | 0.151: drifted, January trips were shorter (winter, less traffic) |
| Decision | OK, no retraining |

Lesson: the same trips (inputs) can take a different time (output). That's "concept drift", and
only the real error can show it; drift on the inputs alone would have missed it. Here it helped the
model (shorter trips are easier); the other direction triggers the error rule.

### Two version problems, solved

- Evidently 0.7.23 (the newest) can't be imported with pandas 3: it imports a pandas function that
  pandas 3 removed, in a part we don't use. `src/monitor.py` puts a stub back before importing it
  (a stub that fails loudly if anything ever calls it); `tests/test_monitor.py` proves drift detection works.
- Evidently sends anonymous usage data by default; `DO_NOT_TRACK=1` is set before it's imported
  (it only sends from its UI service, which we don't run; a test checks the setting).

## Part C: the automatic loop (Airflow)

`pipelines/taxi_monitoring.py`, triggered with the month that just became available (param `month`):

```
download → validate → version_data → monitor → needs_retraining ─┬─ OK      → retrain, reload_api skipped
                                                                  └─ RETRAIN → retrain → reload_api
```

| Task | Does |
|---|---|
| download / validate / version_data | get the month, check its quality (stop on bad data), add it to the DVC data version |
| monitor | `src/monitor.py` (Part B): drift + real error of @production on the month |
| needs_retraining | reads `reports/monitoring/<month>.json`; "OK" skips the rest (pink in the UI) |
| retrain | starts `taxi_training` with `test_month` = the month, waits for it; its register step still needs +1 % |
| reload_api | `POST /reload` so the API serves the new @production at once; skipped if the API isn't running |

`force_retrain` (off by default) retrains even when the monitor says OK: to test the path, or when
people know something the numbers don't show yet.

### Results (model v5, reference April 2025)

| Run | Monitor says | What happened |
|---|---|---|
| 2025-05 | OK: error +3.6 %, no drift | retrain + reload skipped, 3 min 51 s |
| 2025-06 | OK: error +3.0 %, no drift | retrain + reload skipped, ~2.5 min |
| 2025-05, `force_retrain` | OK, forced | training started; challenger 5.171 vs v5 5.300 on May (+2.4 %) → **v6 @production**. But the `retrain` task failed: see below |
| 2025-05, `force_retrain`, after the fix | | not finished: the laptop ran out of memory (0.4 of 7.3 GB free) during training. To test again |

Problem found: tasks call Airflow's internal API with a 5 s timeout. On the busy laptop, "start
taxi_training" took 5.2 s, so the call was retried although it had worked; the retry got "run
already exists" and the task failed (training itself ran fine). Fix: `AIRFLOW__WORKERS__EXECUTION_API_TIMEOUT: "30"`
in docker-compose.yml. Memory: Airflow training + MLflow + RustFS + API needed most of that laptop's
3.5 GB of Docker memory.

### The full loop, on a machine with enough memory (2026-12-17)

New Mac, Docker Desktop with 10 CPUs and ~7.75 GB: the whole stack runs at once (RustFS, MLflow
with 2 workers, Airflow, API, Prometheus, Grafana), peak ~3.3 GB in use. Fresh start: the same data
version (`dvc add` gave the same `data/raw.dvc`), then `taxi_training` with test month 2025-04 and
20 trials -> v1 @production (RMSE 5.119 on April, the same as v5 on the old laptop).

| Run | Monitor says | What happened |
|---|---|---|
| 2025-05, `force_retrain` | OK: error +3.6 % (5.300 vs 5.119), no drift; forced | `retrain` started `taxi_training` (test month May): challenger 5.174 vs v1 5.300 (+2.4 %) → **v2 @production**. `reload_api`: the running API switched to v2 at once. 2 min 16 s in all, training 1.5 min |
| 2025-06 | OK: error −0.3 % vs May (v2), no drift | retrain + reload skipped |

Every step of the loop has now run: monitor → needs_retraining → retrain → register → reload_api,
with the API up the whole time.

## Tests and CI

- `tests/test_monitoring.py`: every metric used by the dashboard or the alerts exists in
  `serving/metrics.py` (a renamed metric would otherwise leave a blank panel and a dead alert),
  every alert has a severity, a description, a `for:` and a test where it fires.
- `tests/test_monitor.py`: same trips = no drift; longer trips + a new rush hour = drift in exactly
  those 2 columns; the error charts are in the report; the retrain rule in 4 cases.
- `tests/test_pipelines.py`: the two DAGs fit together (DAG id, `test_month`, report path and fields
  read by `needs_retraining`), each runs one at a time, `force_retrain` is off by default.
- CI job "Check monitoring config": `promtool check config` + `promtool test rules`.

## Simpler than production

| Here | Production |
|---|---|
| Alerts shown in Prometheus' UI | Alertmanager sends them to Slack, e-mail or an on-call phone (PagerDuty) |
| Prometheus + Grafana in Docker Compose on the laptop | In the cluster (kube-prometheus-stack, Helm), or managed (Amazon Managed Prometheus + Grafana) |
| Reads the one API container | Finds every API Pod by itself (Kubernetes service discovery / ServiceMonitor) |
| 15 days of history on one disk | Long-term storage (Thanos, Mimir) |
