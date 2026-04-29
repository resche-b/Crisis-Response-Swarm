import argparse
import json
import math
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any

# Highway classes used by ingestion and downstream simulation logic.
ALLOWED_HIGHWAYS = {
    "motorway",
    "motorway_link",
    "trunk",
    "trunk_link",
    "primary",
    "primary_link",
    "secondary",
    "secondary_link",
}

# Capacity heuristic per road class (vehicles/hour style relative scaling).
CAPACITY_BY_HIGHWAY = {
    "motorway": 2000,
    "motorway_link": 1200,
    "trunk": 1400,
    "trunk_link": 900,
    "primary": 800,
    "primary_link": 600,
    "secondary": 400,
    "secondary_link": 300,
}

# Fallback speeds if maxspeed is missing (kph).
DEFAULT_SPEED_KPH = {
    "motorway": 96,
    "motorway_link": 64,
    "trunk": 80,
    "trunk_link": 56,
    "primary": 56,
    "primary_link": 48,
    "secondary": 40,
    "secondary_link": 32,
}


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Approximate distance between two lat/lon points in meters."""
    r = 6_371_000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def parse_lanes(value: str | None) -> int | None:
    if not value:
        return None
    raw = value.strip().split(";")[0]
    try:
        return int(float(raw))
    except ValueError:
        return None


def parse_maxspeed_kph(value: str | None) -> float | None:
    """Parse OSM maxspeed tags into kph where possible."""
    if not value:
        return None
    raw = value.strip().lower()
    # Handle lists like "35 mph; 45 mph" by taking first token.
    raw = raw.split(";")[0].strip()
    if raw in {"signals", "variable", "none", "walk"}:
        return None

    if "mph" in raw:
        num = raw.replace("mph", "").strip()
        try:
            return round(float(num) * 1.60934, 2)
        except ValueError:
            return None

    if "km/h" in raw:
        num = raw.replace("km/h", "").strip()
        try:
            return float(num)
        except ValueError:
            return None

    try:
        return float(raw)
    except ValueError:
        return None


def is_oneway(tags: dict[str, Any]) -> bool:
    val = str(tags.get("oneway", "")).strip().lower()
    return val in {"yes", "1", "true"}


def load_overpass(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "elements" not in data or not isinstance(data["elements"], list):
        raise ValueError("Input must be Overpass JSON containing an 'elements' array")
    return data


def build_artifacts(overpass: dict[str, Any], city: str, bbox: dict[str, float] | None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    elements = overpass.get("elements", [])

    # Node lookup from Overpass payload.
    node_lookup: dict[str, dict[str, Any]] = {}
    for el in elements:
        if el.get("type") != "node":
            continue
        node_id = str(el.get("id"))
        if "lat" not in el or "lon" not in el:
            continue
        node_lookup[node_id] = {
            "lat": float(el["lat"]),
            "lon": float(el["lon"]),
            "tags": el.get("tags", {}),
        }

    roads: dict[str, dict[str, Any]] = {}
    node_to_way_ids: dict[str, set[str]] = defaultdict(set)
    edge_rows: list[dict[str, Any]] = []
    highway_counter: Counter[str] = Counter()

    for el in elements:
        if el.get("type") != "way":
            continue
        tags = el.get("tags", {})
        highway = str(tags.get("highway", "")).strip()
        if highway not in ALLOWED_HIGHWAYS:
            continue

        way_id = str(el.get("id"))
        node_ids = [str(n) for n in el.get("nodes", []) if str(n) in node_lookup]
        if len(node_ids) < 2:
            continue

        highway_counter[highway] += 1

        for node_id in node_ids:
            node_to_way_ids[node_id].add(way_id)

        geometry = [
            {
                "lat": node_lookup[nid]["lat"],
                "lon": node_lookup[nid]["lon"],
            }
            for nid in node_ids
        ]

        length_m = 0.0
        for idx in range(len(node_ids) - 1):
            a = node_lookup[node_ids[idx]]
            b = node_lookup[node_ids[idx + 1]]
            seg_m = haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
            length_m += seg_m

            edge_rows.append(
                {
                    "from": node_ids[idx],
                    "to": node_ids[idx + 1],
                    "way_id": way_id,
                    "highway": highway,
                    "name": tags.get("name", f"{highway}:{way_id}"),
                    "segment_length_m": seg_m,
                }
            )

        lanes = parse_lanes(tags.get("lanes"))
        maxspeed_kph = parse_maxspeed_kph(tags.get("maxspeed"))
        if maxspeed_kph is None:
            maxspeed_kph = DEFAULT_SPEED_KPH.get(highway, 35.0)

        capacity = CAPACITY_BY_HIGHWAY.get(highway, 300)
        bidirectional = not is_oneway(tags)
        base_travel_time_min = (length_m / 1000.0) / max(maxspeed_kph, 1.0) * 60.0

        roads[way_id] = {
            "osm_id": way_id,
            "name": tags.get("name", f"{highway}:{way_id}"),
            "highway": highway,
            "oneway": not bidirectional,
            "is_bidirectional": bidirectional,
            "lanes": lanes,
            "maxspeed_kph": maxspeed_kph,
            "capacity_estimate": capacity,
            "node_ids": node_ids,
            "geometry": geometry,
            "length_meters": round(length_m, 2),
            "base_travel_time_minutes": round(base_travel_time_min, 3),
            "from_node": node_ids[0],
            "to_node": node_ids[-1],
            "tags": tags,
        }

    intersection_node_ids = {
        node_id for node_id, way_ids in node_to_way_ids.items() if len(way_ids) >= 2
    }

    # Build graph nodes only for nodes attached to selected roads.
    graph_nodes: dict[str, dict[str, Any]] = {}
    for node_id, way_ids in node_to_way_ids.items():
        base = node_lookup[node_id]
        graph_nodes[node_id] = {
            "id": node_id,
            "coordinates": {"lat": base["lat"], "lon": base["lon"]},
            "tags": base.get("tags", {}),
            "connected_way_ids": sorted(list(way_ids)),
            "is_intersection": node_id in intersection_node_ids,
        }

    adjacency: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)

    for edge in edge_rows:
        road = roads[edge["way_id"]]
        travel_min = (edge["segment_length_m"] / 1000.0) / max(road["maxspeed_kph"], 1.0) * 60.0

        # Always add forward segment.
        adjacency[edge["from"]][edge["to"]] = {
            "way_id": edge["way_id"],
            "road_name": road["name"],
            "highway": road["highway"],
            "segment_length_meters": round(edge["segment_length_m"], 2),
            "base_travel_time_minutes": round(travel_min, 4),
            "is_bidirectional": road["is_bidirectional"],
        }

        # Add reverse segment unless oneway.
        if road["is_bidirectional"]:
            adjacency[edge["to"]][edge["from"]] = {
                "way_id": edge["way_id"],
                "road_name": road["name"],
                "highway": road["highway"],
                "segment_length_meters": round(edge["segment_length_m"], 2),
                "base_travel_time_minutes": round(travel_min, 4),
                "is_bidirectional": road["is_bidirectional"],
            }

    # Connected components on undirected view for structural health checks.
    seen: set[str] = set()
    component_sizes: list[int] = []
    for start in graph_nodes:
        if start in seen:
            continue
        q = deque([start])
        seen.add(start)
        size = 0
        while q:
            cur = q.popleft()
            size += 1
            neighbors = set(adjacency.get(cur, {}).keys())
            for rev_src, rev_neighbors in adjacency.items():
                if cur in rev_neighbors:
                    neighbors.add(rev_src)
            for nxt in neighbors:
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        component_sizes.append(size)

    # Degree-based bottlenecks (top intersection candidates).
    intersection_rank = []
    for node_id in intersection_node_ids:
        out_deg = len(adjacency.get(node_id, {}))
        in_deg = sum(1 for src in adjacency if node_id in adjacency[src])
        degree = out_deg + in_deg
        intersection_rank.append((degree, node_id))
    intersection_rank.sort(reverse=True)

    top_bottlenecks = []
    for degree, node_id in intersection_rank[:20]:
        c = graph_nodes[node_id]["coordinates"]
        top_bottlenecks.append(
            {
                "node_id": node_id,
                "lat": c["lat"],
                "lon": c["lon"],
                "degree": degree,
                "connected_way_count": len(graph_nodes[node_id]["connected_way_ids"]),
            }
        )

    roads_artifact = {
        "city": city,
        "bbox": bbox,
        "road_count": len(roads),
        "roads": roads,
    }

    road_network_artifact = {
        "city": city,
        "bbox": bbox,
        "node_count": len(graph_nodes),
        "intersection_count": len(intersection_node_ids),
        "nodes": graph_nodes,
        "adjacency": dict(adjacency),
    }

    stats_artifact = {
        "city": city,
        "bbox": bbox,
        "totals": {
            "road_count": len(roads),
            "node_count": len(graph_nodes),
            "intersection_count": len(intersection_node_ids),
            "connected_components": len(component_sizes),
            "largest_component_size": max(component_sizes) if component_sizes else 0,
        },
        "highway_mix": dict(highway_counter),
        "component_sizes": sorted(component_sizes, reverse=True),
        "top_bottlenecks": top_bottlenecks,
    }

    return roads_artifact, road_network_artifact, stats_artifact


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Preprocess raw Overpass road payload into graph-ready road artifacts"
    )
    parser.add_argument("--input", required=True, help="Path to raw Overpass JSON payload")
    parser.add_argument("--output-dir", required=True, help="Directory for output JSON artifacts")
    parser.add_argument("--city", default="unknown-city", help="City label written into outputs")
    parser.add_argument(
        "--bbox",
        default="",
        help="Optional bbox as south,west,north,east for metadata",
    )

    args = parser.parse_args()
    input_path = Path(args.input)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    bbox = None
    if args.bbox:
        try:
            s, w, n, e = [float(x.strip()) for x in args.bbox.split(",")]
            bbox = {"south": s, "west": w, "north": n, "east": e}
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"Invalid --bbox format. Use south,west,north,east. Error: {exc}")

    overpass = load_overpass(input_path)
    roads, road_network, stats = build_artifacts(overpass, args.city, bbox)

    write_json(output_dir / "roads.json", roads)
    write_json(output_dir / "road_network.json", road_network)
    write_json(output_dir / "road_stats.json", stats)

    print(json.dumps({
        "ok": True,
        "input": str(input_path),
        "output_dir": str(output_dir),
        "roads": roads["road_count"],
        "nodes": road_network["node_count"],
        "intersections": road_network["intersection_count"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
