"""Overpass: reads OpenStreetMap data — this script asks for main road types inside a map box."""
from __future__ import annotations

import argparse
import json
from typing import Any

import httpx

from shared import (
    USER_AGENT,
    add_geocode_or_bbox_args,
    http_client,
    resolve_bbox,
)


def query_roads(
    client: httpx.Client,
    overpass_base: str,
    south: float,
    west: float,
    north: float,
    east: float,
) -> dict[str, Any]:
    q = f"""
[out:json][timeout:90];
way["highway"~"^motorway|trunk|primary|secondary$"]({south},{west},{north},{east});
(._;>;);
out body;
""".strip()
    r = client.post(
        f"{overpass_base.rstrip('/')}/api/interpreter",
        content=q,
        headers={"User-Agent": USER_AGENT, "Content-Type": "text/plain; charset=utf-8"},
    )
    r.raise_for_status()
    return r.json()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    add_geocode_or_bbox_args(p)
    p.add_argument(
        "--overpass-url",
        default="https://overpass-api.de",
        help="Overpass instance base URL.",
    )
    args = p.parse_args()
    with http_client() as client:
        s, w, n, e = resolve_bbox(client, args)
        raw = query_roads(client, args.overpass_url, s, w, n, e)
    elements = raw.get("elements") or []
    ways = [e for e in elements if e.get("type") == "way"]
    nodes = [e for e in elements if e.get("type") == "node"]
    out = {
        "source": "osm_overpass_roads",
        "bbox": {"south": s, "west": w, "north": n, "east": e},
        "way_count": len(ways),
        "node_count": len(nodes),
        "sample_first_way_tags": (ways[0].get("tags") if ways else None),
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
