"""Census Data API: returns published ACS 5-year stats (here: population by tract or by place)."""
from __future__ import annotations

import argparse
import json
from typing import Any
from urllib.parse import urlencode

import httpx

from shared import http_client

ACS5_2022 = "https://api.census.gov/data/2022/acs/acs5"
VARS = "NAME,B01001_001E"


def fetch_tracts(
    client: httpx.Client, state_fips: str, county_fips: str, limit: int
) -> list[Any]:
    in_clause = f"state:{state_fips} county:{county_fips}"
    url = f"{ACS5_2022}?{urlencode({'get': VARS, 'for': 'tract:*', 'in': in_clause, 'limit': str(limit)})}"
    r = client.get(url)
    r.raise_for_status()
    return r.json()


def fetch_place(client: httpx.Client, state_fips: str, place_fips: str) -> list[Any]:
    url = f"{ACS5_2022}?get={VARS}&for=place:{place_fips}&in=state:{state_fips}"
    r = client.get(url)
    r.raise_for_status()
    return r.json()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("tracts", help="List tract rows (limited) in a county.")
    t.add_argument("--state", required=True, help="2-digit state FIPS, e.g. 12")
    t.add_argument("--county", required=True, help="3-digit county FIPS, e.g. 086")
    t.add_argument("--limit", type=int, default=5)

    pl = sub.add_parser("place", help="Place-level total population.")
    pl.add_argument("--state", required=True, help="2-digit state FIPS")
    pl.add_argument("--place", required=True, help="5-digit place FIPS, e.g. 45000 for Miami city")

    args = p.parse_args()
    with http_client() as client:
        if args.cmd == "tracts":
            data = fetch_tracts(client, args.state, args.county, args.limit)
        else:
            data = fetch_place(client, args.state, args.place)
    print(
        json.dumps(
            {
                "source": "census_data_api_acs5_2022",
                "subcommand": args.cmd,
                "get_variables": VARS,
                "data": data,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
