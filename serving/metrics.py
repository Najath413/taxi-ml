"""Numbers about the running API, for Prometheus ("metrics").

GET /metrics shows them as plain text; Prometheus reads that page every 15 s and keeps the history,
Grafana draws it (monitoring/). Three kinds of numbers:

    Counter    only goes up: "requests so far". Prometheus turns it into "requests per second".
    Histogram  counts values into buckets: "how many answers took <0.1 s, <0.25 s, ...". From it
               Prometheus computes averages and percentiles (p95 = 95% of answers were faster).
    Gauge      a value that goes up and down: "which model version is loaded".

Labels split a number: requests{path="/predict", status="200"}. Keep label values FEW: every
combination is stored separately, so never put a trip's own values (zones, times) in a label.

Also included automatically: the process's memory, CPU time and open files (process_* metrics).
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram, disable_created_metrics

disable_created_metrics()  # skip the extra "..._created" timestamp per counter: unused, only noise

REQUESTS = Counter(
    "taxi_api_requests_total",
    "HTTP requests answered, by endpoint and status code",
    ["method", "path", "status"],
)

LATENCY = Histogram(
    "taxi_api_request_duration_seconds",
    "Time to answer an HTTP request",
    ["method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)

# What the model SEES and SAYS. If these shapes change over the days, the trips changed (drift):
# an early warning, long before the real trip times are known.
PREDICTED_MINUTES = Histogram(
    "taxi_api_predicted_duration_minutes",
    "Predicted trip duration",
    buckets=(2, 5, 10, 15, 20, 30, 45, 60, 90, 120),
)

TRIP_DISTANCE = Histogram(
    "taxi_api_trip_distance_miles",
    "Trip distance in the prediction requests",
    buckets=(0.5, 1, 2, 3, 5, 10, 20, 50),
)

# Which model is serving: always 1, the information is in the labels. After /reload or a restart
# the version label changes, so a dashboard shows exactly when a new model went live.
MODEL_INFO = Gauge(
    "taxi_api_model_info",
    "The model being served (value is always 1)",
    ["name", "alias", "version"],
)


def set_model(name: str, alias: str, version: str) -> None:
    """Record the model now loaded (forgetting the one before)."""
    MODEL_INFO.clear()
    MODEL_INFO.labels(name=name, alias=alias, version=version).set(1)
