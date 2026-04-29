"""Census Geocoder: for a lat/lon, returns which Census areas contain that point (FIPS codes)."""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from typing import Any, Optional

import httpx

from shared import http_client


@dataclass
class CensusContext:
    state_fips: str
    county_fips: str
    place_fips: Optional[str]
    place_name: Optional[str]
    full_geographies: dict[str, Any]


def geographies_for_point(client: httpx.Client, lon: float, lat: float) -> CensusContext:
    params = {
        "x": str(lon),
        "y": str(lat),
        "benchmark": "Public_AR_Census2020",
        "vintage": "Census2020_Census2020",
        "format": "json",
    }
    r = client.get(
        "https://geocoding.geo.census.gov/geocoder/geographies/coordinates",
        params=params,
    )
    r.raise_for_status()
    data = r.json()
    geos = (data.get("result") or {}).get("geographies") or {}
    counties = geos.get("Counties") or []
    places = geos.get("Incorporated Places") or []
    states = geos.get("States") or []
    if not counties or not states:
        raise RuntimeError("Census geocoder: missing Counties/States in response")
    cty, st = counties[0], states[0]
    pl: Optional[dict] = places[0] if places else None
    return CensusContext(
        state_fips=str(st.get("STATE", "")).zfill(2),
        county_fips=str(cty.get("COUNTY", "")).zfill(3),
        place_fips=str(pl["PLACE"]).zfill(5) if pl and pl.get("PLACE") is not None else None,
        place_name=pl.get("NAME") if pl else None,
        full_geographies=geos,
    )


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--lat", type=float, required=True)
    p.add_argument("--lon", type=float, required=True)
    p.add_argument(
        "--full",
        action="store_true",
        help="Include full 'geographies' object (large JSON).",
    )
    args = p.parse_args()
    with http_client() as client:
        ctx = geographies_for_point(client, args.lon, args.lat)
    d = asdict(ctx)
    if not args.full:
        del d["full_geographies"]
    print(
        json.dumps(
            {
                "source": "census_bureau_geocoder_geographies",
                "result": d,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
