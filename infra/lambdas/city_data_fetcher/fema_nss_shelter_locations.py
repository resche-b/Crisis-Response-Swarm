"""FEMA (ArcGIS): NSS layer “Shelter Locations” — registered shelter facilities (not live “open now” only)."""
from __future__ import annotations

import argparse
import json

import httpx

from shared import add_geocode_or_bbox_args, http_client, resolve_bbox

NSS_SHELTER_LOCATIONS_LAYER = 5
FEMA_NSS_QUERY = (
    "https://gis.fema.gov/arcgis/rest/services/NSS/FEMA_NSS/FeatureServer/"
    f"{NSS_SHELTER_LOCATIONS_LAYER}/query"
)


def query_shelter_locations(
    client: httpx.Client,
    west: float,
    south: float,
    east: float,
    north: float,
    max_records: int,
) -> dict:
    geom = json.dumps(
        {
            "xmin": west,
            "ymin": south,
            "xmax": east,
            "ymax": north,
            "spatialReference": {"wkid": 4326},
        }
    )
    params = {
        "f": "json",
        "where": "1=1",
        "geometry": geom,
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
        "outFields": (
            "shelter_id,shelter_name,address_1,city,state,zip,"
            "evacuation_capacity,latitude,longitude,shelter_status_code"
        ),
        "returnGeometry": "true",
        "resultRecordCount": str(max_records),
    }
    r = client.get(FEMA_NSS_QUERY, params=params)
    r.raise_for_status()
    return r.json()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    add_geocode_or_bbox_args(p)
    p.add_argument("--limit", type=int, default=20)
    args = p.parse_args()
    with http_client() as client:
        s, w, n, e = resolve_bbox(client, args)
        data = query_shelter_locations(client, w, s, e, n, args.limit)
    feats = data.get("features") or []
    out = {
        "source": "fema_arcgis_nss_shelter_locations",
        "layer": NSS_SHELTER_LOCATIONS_LAYER,
        "bbox": {"south": s, "west": w, "north": n, "east": e},
        "feature_count": len(feats),
        "first_feature_attributes": (feats[0].get("attributes") if feats else None),
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
