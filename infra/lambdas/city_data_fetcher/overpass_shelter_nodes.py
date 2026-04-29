"""Overpass: reads OpenStreetMap — this script asks for points tagged as emergency shelters in a map box."""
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


def query_shelters(
    client: httpx.Client,
    overpass_base: str,
    south: float,
    west: float,
    north: float,
    east: float,
    cap: int,
) -> dict[str, Any]:
    q = f"""
[out:json][timeout:30];
(
  node["emergency"="shelter"]({south},{west},{north},{east});
);
out {cap};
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
    p.add_argument("--cap", type=int, default=25)
    args = p.parse_args()
    with http_client() as client:
        s, w, n, e = resolve_bbox(client, args)
        raw = query_shelters(client, args.overpass_url, s, w, n, e, args.cap)
    elements = raw.get("elements") or []
    out = {
        "source": "osm_overpass_shelter_nodes",
        "bbox": {"south": s, "west": w, "north": n, "east": e},
        "element_count": len(elements),
        "sample": elements[:3],
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
