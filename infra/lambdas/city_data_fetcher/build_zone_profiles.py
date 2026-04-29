"""
Build enriched zone profiles by joining Census tract demographics with optional
facility and road-network context.

This script is deterministic and intended to run before LLM usage. It produces
compact zone records for placement, spawn weighting, and local-context retrieval.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

ACS_BASE = "https://api.census.gov/data/2022/acs/acs5"
TRACTS_GEOJSON_URL = (
    "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Tracts_Blocks/MapServer/4/query"
)

# Demographic fields used to derive age/wealth/poverty/vehicle signals.
ACS_VARS = [
    "NAME",
    "B01001_001E",  # total population
    "B19013_001E",  # median household income
    "B17001_001E",  # poverty denominator
    "B17001_002E",  # below poverty
    "B11001_001E",  # households total
    "B08201_002E",  # households with no vehicle
    # 65+ male
    "B01001_020E",
    "B01001_021E",
    "B01001_022E",
    "B01001_023E",
    "B01001_024E",
    "B01001_025E",
    # 65+ female
    "B01001_044E",
    "B01001_045E",
    "B01001_046E",
    "B01001_047E",
    "B01001_048E",
    "B01001_049E",
]


def to_int(value: str | None) -> int:
    if value is None:
        return 0
    v = str(value).strip()
    if v in {"", "null", "None", "-666666666"}:
        return 0
    try:
        return int(float(v))
    except ValueError:
        return 0


def to_float(value: str | None) -> float | None:
    if value is None:
        return None
    v = str(value).strip()
    if v in {"", "null", "None", "-666666666"}:
        return None
    try:
        return float(v)
    except ValueError:
        return None


def safe_ratio(numerator: float, denominator: float) -> float:
    if denominator <= 0:
        return 0.0
    return numerator / denominator


def point_in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    """Ray-casting point-in-polygon for one linear ring."""
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        intersects = (yi > lat) != (yj > lat) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) + 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def point_in_polygon(lon: float, lat: float, polygon_coords: list[list[list[float]]]) -> bool:
    """Check polygon with holes: first ring outer, others holes."""
    if not polygon_coords:
        return False
    if not point_in_ring(lon, lat, polygon_coords[0]):
        return False
    for hole in polygon_coords[1:]:
        if point_in_ring(lon, lat, hole):
            return False
    return True


def point_in_geometry(lon: float, lat: float, geom: dict[str, Any]) -> bool:
    gtype = geom.get("type")
    coords = geom.get("coordinates", [])
    if gtype == "Polygon":
        return point_in_polygon(lon, lat, coords)
    if gtype == "MultiPolygon":
        return any(point_in_polygon(lon, lat, poly) for poly in coords)
    return False


def fetch_tract_geojson(client: httpx.Client, state_fips: str, county_fips: str) -> dict[str, Any]:
    params = {
        "where": f"STATE='{state_fips}' AND COUNTY='{county_fips}'",
        "outFields": "GEOID,NAME,STATE,COUNTY,TRACT,BASENAME",
        "returnGeometry": "true",
        "outSR": "4326",
        "f": "geojson",
    }
    r = client.get(TRACTS_GEOJSON_URL, params=params, timeout=120.0)
    r.raise_for_status()
    return r.json()


def fetch_acs_tracts(client: httpx.Client, state_fips: str, county_fips: str) -> list[list[str]]:
    q = {
        "get": ",".join(ACS_VARS),
        "for": "tract:*",
        "in": f"state:{state_fips} county:{county_fips}",
    }
    r = client.get(f"{ACS_BASE}?{urlencode(q)}", timeout=120.0)
    r.raise_for_status()
    return r.json()


def load_osm_facilities(path: Path) -> list[dict[str, Any]]:
    """Parse Overpass nwr+center output into point facilities."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: list[dict[str, Any]] = []
    for el in raw.get("elements", []):
        tags = el.get("tags", {})
        ftype = tags.get("amenity")
        if not ftype:
            continue
        lat = None
        lon = None
        if "lat" in el and "lon" in el:
            lat = float(el["lat"])
            lon = float(el["lon"])
        elif "center" in el and isinstance(el["center"], dict):
            lat = float(el["center"].get("lat"))
            lon = float(el["center"].get("lon"))
        if lat is None or lon is None:
            continue
        out.append(
            {
                "source": "osm",
                "id": str(el.get("id")),
                "type": ftype,
                "name": tags.get("name"),
                "lat": lat,
                "lon": lon,
            }
        )
    return out


def load_fema_facilities(path: Path) -> list[dict[str, Any]]:
    """Parse FEMA FeatureServer query response into point facilities."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    out: list[dict[str, Any]] = []
    for feat in raw.get("features", []):
        attrs = feat.get("attributes", {})
        geom = feat.get("geometry") or {}
        lat = attrs.get("latitude") if attrs.get("latitude") not in (None, "") else None
        lon = attrs.get("longitude") if attrs.get("longitude") not in (None, "") else None
        if lat is None or lon is None:
            # ArcGIS geometry can hold x/y
            lon = geom.get("x")
            lat = geom.get("y")
        if lat is None or lon is None:
            continue
        out.append(
            {
                "source": "fema_nss",
                "id": str(attrs.get("shelter_id") or attrs.get("objectid") or ""),
                "type": "shelter",
                "name": attrs.get("shelter_name"),
                "lat": float(lat),
                "lon": float(lon),
            }
        )
    return out


def load_road_nodes(path: Path) -> tuple[list[dict[str, Any]], dict[str, int]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    nodes = []
    for node_id, node in raw.get("nodes", {}).items():
        c = node.get("coordinates", {})
        if "lat" not in c or "lon" not in c:
            continue
        nodes.append(
            {
                "id": str(node_id),
                "lat": float(c["lat"]),
                "lon": float(c["lon"]),
                "is_intersection": bool(node.get("is_intersection", False)),
            }
        )

    # Approximate node degree using adjacency out + in.
    adjacency = raw.get("adjacency", {})
    out_deg: dict[str, int] = {str(k): len(v) for k, v in adjacency.items()}
    in_deg: dict[str, int] = defaultdict(int)
    for src, nbrs in adjacency.items():
        for dst in nbrs.keys():
            in_deg[str(dst)] += 1
    degree: dict[str, int] = {}
    all_ids = set(out_deg.keys()) | set(in_deg.keys())
    for nid in all_ids:
        degree[nid] = out_deg.get(nid, 0) + in_deg.get(nid, 0)
    return nodes, degree


def enrich_zones(
    tract_geo: dict[str, Any],
    acs_rows: list[list[str]],
    city: str,
    facilities: list[dict[str, Any]],
    road_nodes: list[dict[str, Any]],
    node_degree: dict[str, int],
) -> list[dict[str, Any]]:
    header = acs_rows[0]
    idx = {name: i for i, name in enumerate(header)}

    acs_by_geoid: dict[str, dict[str, Any]] = {}
    for row in acs_rows[1:]:
        state = row[idx["state"]]
        county = row[idx["county"]]
        tract = row[idx["tract"]]
        geoid = f"{state}{county}{tract}"
        acs_by_geoid[geoid] = {col: row[i] for i, col in enumerate(header)}

    zones: list[dict[str, Any]] = []
    for feat in tract_geo.get("features", []):
        props = feat.get("properties", {})
        geoid = str(props.get("GEOID"))
        geom = feat.get("geometry")
        if not geoid or not geom:
            continue
        acs = acs_by_geoid.get(geoid, {})

        pop_total = to_int(acs.get("B01001_001E"))
        income_median = to_float(acs.get("B19013_001E"))
        poverty_total = to_int(acs.get("B17001_001E"))
        poverty_below = to_int(acs.get("B17001_002E"))
        hh_total = to_int(acs.get("B11001_001E"))
        hh_no_vehicle = to_int(acs.get("B08201_002E"))

        elderly_total = sum(
            to_int(acs.get(v))
            for v in [
                "B01001_020E",
                "B01001_021E",
                "B01001_022E",
                "B01001_023E",
                "B01001_024E",
                "B01001_025E",
                "B01001_044E",
                "B01001_045E",
                "B01001_046E",
                "B01001_047E",
                "B01001_048E",
                "B01001_049E",
            ]
        )

        zone_facilities = []
        f_counts: dict[str, int] = defaultdict(int)
        for f in facilities:
            if point_in_geometry(f["lon"], f["lat"], geom):
                zone_facilities.append(
                    {
                        "id": f["id"],
                        "source": f["source"],
                        "type": f["type"],
                        "name": f.get("name"),
                        "lat": f["lat"],
                        "lon": f["lon"],
                    }
                )
                f_counts[f["type"]] += 1

        zone_nodes = []
        intersection_count = 0
        degree_sum = 0
        for n in road_nodes:
            if point_in_geometry(n["lon"], n["lat"], geom):
                zone_nodes.append(n["id"])
                if n["is_intersection"]:
                    intersection_count += 1
                degree_sum += node_degree.get(n["id"], 0)

        avg_degree = safe_ratio(degree_sum, len(zone_nodes))

        zones.append(
            {
                "zone_id": f"zone_{geoid}",
                "city": city,
                "geoid": geoid,
                "name": props.get("NAME") or props.get("BASENAME"),
                "state_fips": props.get("STATE"),
                "county_fips": props.get("COUNTY"),
                "tract_code": props.get("TRACT"),
                "demographics": {
                    "population_total": pop_total,
                    "elderly_65_plus": elderly_total,
                    "elderly_percentage": round(safe_ratio(elderly_total, pop_total) * 100.0, 4),
                    "median_household_income": income_median,
                    "poverty_rate": round(safe_ratio(poverty_below, poverty_total) * 100.0, 4),
                    "vehicle_ownership_rate": round(
                        (1.0 - safe_ratio(hh_no_vehicle, hh_total)) * 100.0, 4
                    ),
                },
                "facilities": {
                    "counts": dict(f_counts),
                    "items": zone_facilities,
                },
                "road_access": {
                    "road_node_count": len(zone_nodes),
                    "intersection_count": intersection_count,
                    "avg_node_degree": round(avg_degree, 4),
                },
            }
        )

    return zones


def main() -> int:
    parser = argparse.ArgumentParser(description="Build enriched population zones for simulation ingestion")
    parser.add_argument("--city", required=True)
    parser.add_argument("--state-fips", required=True, help="2-digit FIPS (e.g. 12)")
    parser.add_argument("--county-fips", required=True, help="3-digit FIPS (e.g. 086)")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--road-network-file", default="", help="Optional road_network.json for access metrics")
    parser.add_argument("--osm-poi-file", default="", help="Optional Overpass emergency POI raw JSON")
    parser.add_argument("--fema-shelter-file", default="", help="Optional FEMA NSS raw JSON")
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(120.0, connect=30.0)) as client:
        tract_geo = fetch_tract_geojson(client, args.state_fips, args.county_fips)
        acs_rows = fetch_acs_tracts(client, args.state_fips, args.county_fips)

    facilities: list[dict[str, Any]] = []
    if args.osm_poi_file:
        facilities.extend(load_osm_facilities(Path(args.osm_poi_file)))
    if args.fema_shelter_file:
        facilities.extend(load_fema_facilities(Path(args.fema_shelter_file)))

    road_nodes: list[dict[str, Any]] = []
    node_degree: dict[str, int] = {}
    if args.road_network_file:
        road_nodes, node_degree = load_road_nodes(Path(args.road_network_file))

    zones = enrich_zones(
        tract_geo=tract_geo,
        acs_rows=acs_rows,
        city=args.city,
        facilities=facilities,
        road_nodes=road_nodes,
        node_degree=node_degree,
    )

    zone_profiles = {
        "city": args.city,
        "state_fips": args.state_fips,
        "county_fips": args.county_fips,
        "zone_count": len(zones),
        "zones": zones,
    }

    facility_totals: dict[str, int] = defaultdict(int)
    for z in zones:
        for k, v in z["facilities"]["counts"].items():
            facility_totals[k] += int(v)

    zone_stats = {
        "city": args.city,
        "zone_count": len(zones),
        "population_total": sum(z["demographics"]["population_total"] for z in zones),
        "median_income_avg": round(
            safe_ratio(
                sum(
                    z["demographics"]["median_household_income"] or 0.0
                    for z in zones
                ),
                len(zones),
            ),
            2,
        ),
        "facility_totals": dict(facility_totals),
    }

    (output_dir / "zones.geojson").write_text(json.dumps(tract_geo, indent=2), encoding="utf-8")
    (output_dir / "zone_profiles.json").write_text(json.dumps(zone_profiles, indent=2), encoding="utf-8")
    (output_dir / "zone_stats.json").write_text(json.dumps(zone_stats, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "city": args.city,
                "zones": len(zones),
                "population_total": zone_stats["population_total"],
                "output_dir": str(output_dir),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

