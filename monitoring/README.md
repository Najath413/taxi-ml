# Monitoring (Phase 6)

Is the prediction API healthy right now? Part A of Phase 6 answers it with three pieces, all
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

## Tests and CI

- `tests/test_monitoring.py`: every metric used by the dashboard or the alerts exists in
  `serving/metrics.py` (a renamed metric would otherwise leave a blank panel and a dead alert),
  every alert has a severity, a description, a `for:` and a test where it fires.
- CI job "Check monitoring config": `promtool check config` + `promtool test rules`.

## Simpler than production

| Here | Production |
|---|---|
| Alerts shown in Prometheus' UI | Alertmanager sends them to Slack, e-mail or an on-call phone (PagerDuty) |
| Prometheus + Grafana in Docker Compose on the laptop | In the cluster (kube-prometheus-stack, Helm), or managed (Amazon Managed Prometheus + Grafana) |
| Reads the one API container | Finds every API Pod by itself (Kubernetes service discovery / ServiceMonitor) |
| 15 days of history on one disk | Long-term storage (Thanos, Mimir) |
