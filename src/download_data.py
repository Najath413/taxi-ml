"""
Download NYC TLC taxi trip data (Parquet) for given months.

Usage:
    python src/download_data.py                      # default: green, 2025-01..2025-03
    python src/download_data.py --taxi yellow --months 2025-01 2025-02
"""
import argparse
from pathlib import Path

import requests

BASE_URL = "https://d37ci6vzurychx.cloudfront.net/trip-data"
ZONE_URL = "https://d37ci6vzurychx.cloudfront.net/misc/taxi_zone_lookup.csv"
RAW_DIR = Path(__file__).resolve().parent.parent / "data" / "raw"


def download(url: str, dest: Path) -> None:
    if dest.exists():
        print(f"[skip] {dest.name} already exists")
        return
    print(f"[get ] {url}")
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        tmp = dest.with_suffix(dest.suffix + ".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                f.write(chunk)
        tmp.rename(dest)
    print(f"[done] {dest.name} ({dest.stat().st_size / 1e6:.1f} MB)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--taxi", default="green", choices=["green", "yellow"])
    parser.add_argument("--months", nargs="+", default=["2025-01", "2025-02", "2025-03"])
    args = parser.parse_args()

    RAW_DIR.mkdir(parents=True, exist_ok=True)

    for month in args.months:
        name = f"{args.taxi}_tripdata_{month}.parquet"
        download(f"{BASE_URL}/{name}", RAW_DIR / name)

    download(ZONE_URL, RAW_DIR / "taxi_zone_lookup.csv")


if __name__ == "__main__":
    main()
