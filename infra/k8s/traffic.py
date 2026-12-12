"""Send a steady stream of requests to the API and report, every second, what answered.

Use it while you break or update something (see infra/k8s/README.md): it shows whether users
would have noticed. Each line: seconds since start, requests OK / failed, and which Pod and
model / image version answered.

    python infra/k8s/traffic.py                     # 60 s against http://127.0.0.1:30080
    python infra/k8s/traffic.py --seconds 120 --path /predict

127.0.0.1, not "localhost": on Windows, localhost first tries IPv6 and waits ~1 s per request.

Standard library only, so it runs with any Python 3.
"""

import argparse
import json
import time
import urllib.error
import urllib.request
from collections import Counter

TRIP = {"PULocationID": 74, "DOLocationID": 75, "trip_distance": 1.8, "pickup_datetime": "2025-03-04T08:15:00"}


def call(url: str, path: str, timeout: float) -> tuple[bool, str]:
    """One request. Returns (worked?, what answered or what went wrong)."""
    if path == "/predict":
        req = urllib.request.Request(url + path, data=json.dumps(TRIP).encode(), headers={"Content-Type": "application/json"})
    else:
        req = urllib.request.Request(url + path)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read())
        who = body.get("instance", "?")                       # /health says which Pod answered
        version = body.get("model_version", "?")
        return True, f"{who} (model v{version})"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        return False, type(getattr(e, "reason", e)).__name__


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:30080")
    parser.add_argument("--path", default="/health", choices=["/health", "/predict"])
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--rate", type=float, default=5, help="requests per second")
    parser.add_argument("--timeout", type=float, default=2)
    args = parser.parse_args()

    start = time.monotonic()
    total, failed = Counter(), Counter()
    second, ok_now, fail_now, seen_now = 0, 0, 0, Counter()

    def report() -> None:
        answers = ", ".join(f"{k} x{v}" for k, v in seen_now.most_common())
        print(f"{second:4d}s  ok {ok_now:3d}  failed {fail_now:3d}  {answers}", flush=True)

    while (elapsed := time.monotonic() - start) < args.seconds:
        if int(elapsed) > second:            # a new second started: print the last one
            report()
            second, ok_now, fail_now, seen_now = int(elapsed), 0, 0, Counter()
        worked, what = call(args.url, args.path, args.timeout)
        seen_now[what] += 1
        if worked:
            ok_now += 1
            total[what] += 1
        else:
            fail_now += 1
            failed[what] += 1
        time.sleep(max(0.0, 1 / args.rate - 0.001))
    report()

    print(f"\nTOTAL: {sum(total.values())} ok, {sum(failed.values())} failed")
    for what, n in total.most_common():
        print(f"  ok      {n:5d}  {what}")
    for what, n in failed.most_common():
        print(f"  failed  {n:5d}  {what}")


if __name__ == "__main__":
    main()
