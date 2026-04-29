"""Shared bits: HTTP client, Nominatim geocode, and resolving a bbox from city/state or four corner args."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Generator

import httpx

USER_AGENT = "CrisisResponseSwarm-city-data-fetcher/1.0 (ops@crisis-response-swarm.local)"


@dataclass
class GeocodeResult:
    display_name: str
    lat: float
    lon: float
    bbox_south: float
    bbox_west: float
    bbox_north: float
    bbox_east: float


def geocode_nominatim(
    client: httpx.Client, city: str, state: str
) -> GeocodeResult:
    params = {
        "city": city,
        "state": state,
        "country": "usa",
        "format": "json",
        "limit": 1,
    }
    r = client.get(
        "https://nominatim.openstreetmap.org/search",
        params=params,
        headers={"User-Agent": USER_AGENT},
    )
    r.raise_for_status()
    rows = r.json()
    if not rows:
        raise RuntimeError(f"Nominatim: no result for {city}, {state}")
    row = rows[0]
    bbox = [float(x) for x in row["boundingbox"]]
    south, north, west, east = bbox[0], bbox[1], bbox[2], bbox[3]
    return GeocodeResult(
        display_name=row.get("display_name", ""),
        lat=float(row["lat"]),
        lon=float(row["lon"]),
        bbox_south=south,
        bbox_west=west,
        bbox_north=north,
        bbox_east=east,
    )


@contextmanager
def http_client() -> Generator[httpx.Client, None, None]:
    with httpx.Client(
        follow_redirects=True, timeout=httpx.Timeout(120.0, connect=30.0)
    ) as c:
        yield c


def add_geocode_or_bbox_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--city", help="With --state: Nominatim geocode to get bbox.")
    p.add_argument("--state", help="USPS, e.g. FL")
    p.add_argument(
        "--south", type=float, help="Bbox south latitude (WGS84), if not using city/state"
    )
    p.add_argument("--west", type=float, help="Bbox west longitude")
    p.add_argument("--north", type=float, help="Bbox north latitude")
    p.add_argument("--east", type=float, help="Bbox east longitude")


def resolve_bbox(client: httpx.Client, args: argparse.Namespace) -> tuple[float, float, float, float]:
    has_cs = bool(args.city and args.state)
    has_bbox = all(
        getattr(args, k, None) is not None for k in ("south", "west", "north", "east")
    )
    if has_cs and has_bbox:
        raise SystemExit("Use either city/state or explicit bbox, not both")
    if not has_cs and not has_bbox:
        raise SystemExit("Provide --city and --state, or all of --south --west --north --east")
    if has_cs:
        g = geocode_nominatim(client, args.city, args.state)
        return (g.bbox_south, g.bbox_west, g.bbox_north, g.bbox_east)
    return (args.south, args.west, args.north, args.east)
