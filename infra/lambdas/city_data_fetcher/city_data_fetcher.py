from __future__ import annotations
import logging
import json
import os
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import boto3
from shared import http_client, geocode_nominatim
from census_geocoder_geographies import geographies_for_point
from overpass_roads import query_roads
from overpass_emergency_pois import query_pois
from overpass_shelter_nodes import query_shelters
from fema_nss_shelter_locations import FEMA_NSS_QUERY
from preprocess_roads import build_artifacts
from build_zone_profiles import (
    fetch_tract_geojson,
    fetch_acs_tracts,
    load_osm_facilities,
    load_fema_facilities,
    load_road_nodes,
    enrich_zones,
    safe_ratio,
)

CITY_DATA_BUCKET_NAME = os.environ["CITY_DATA_BUCKET_NAME"]
SIMULATION_METADATA_TABLE = os.environ["SIMULATION_METADATA_TABLE"]
OVERPASS_URL = "https://overpass-api.de"

s3 = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")
simulation_metadata_table = dynamodb.Table(SIMULATION_METADATA_TABLE)
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()

def _prefix(simulation_id: str) -> str:
    return f"city-data/{simulation_id}"

def _s3_key(simulation_id: str, suffix: str) -> str:
    return f"{_prefix(simulation_id)}/{suffix}"

def _put_json(simulation_id: str, suffix: str, payload: Any) -> str:
    key = _s3_key(simulation_id, suffix)
    logger.info("s3_put_start simulation_id=%s key=%s", simulation_id, key)
    s3.put_object(
        Bucket=CITY_DATA_BUCKET_NAME,
        Key=key,
        Body=json.dumps(payload).encode("utf-8"),
        ContentType="application/json",
    )
    logger.info("s3_put_done simulation_id=%s key=%s", simulation_id, key)
    return key

def _parse_sqs_records(event: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for record in event.get("Records", []):
        body = json.loads(record["body"])
        out.append(body)
    return out

def _write_tmp_json(path: str, payload: Any) -> Path:
    """Write JSON payload to /tmp and return Path (used by helper loaders needing files)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload), encoding="utf-8")
    return p


def _normalize_fips(state_fips: str, county_fips: str) -> tuple[str, str]:
    """
    Normalize FIPS to the exact format zone enrichment expects:
    - state_fips: 2 digits
    - county_fips: 3 digits
    Accepts county as '086' or combined '12086'.
    """
    sf = str(state_fips).zfill(2)
    cf_raw = str(county_fips)
    if len(cf_raw) == 5 and cf_raw.startswith(sf):
        cf = cf_raw[2:]
    else:
        cf = cf_raw
    return sf, cf.zfill(3)


def _fetch_fema_shelter_locations_paged(
    client,
    west: float,
    south: float,
    east: float,
    north: float,
    page_size: int = 200,
    max_pages: int = 50,
) -> dict[str, Any]:
    """
    Fetch FEMA NSS layer 5 shelter features using ArcGIS pagination.
    Returns one merged feature collection-like dict.
    """
    geometry = {
        "xmin": west,
        "ymin": south,
        "xmax": east,
        "ymax": north,
        "spatialReference": {"wkid": 4326},
    }

    all_features: list[dict[str, Any]] = []
    offset = 0

    for _ in range(max_pages):
        params = {
            "f": "json",
            "where": "1=1",
            "geometry": json.dumps(geometry),
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": (
                "shelter_id,shelter_name,address_1,city,state,zip,"
                "evacuation_capacity,latitude,longitude,shelter_status_code"
            ),
            "returnGeometry": "true",
            "resultOffset": str(offset),
            "resultRecordCount": str(page_size),
        }

        r = client.get(FEMA_NSS_QUERY, params=params, timeout=120.0)
        r.raise_for_status()
        page = r.json()
        features = page.get("features") or []

        if not features:
            break

        all_features.extend(features)

        # If server returned less than requested, we reached the end.
        if len(features) < page_size:
            break

        offset += len(features)

    return {
        "type": "FeatureCollection",
        "features": all_features,
        "count": len(all_features),
        "bbox": {
            "south": south,
            "west": west,
            "north": north,
            "east": east,
        },
    }


def _build_zone_outputs(
    city: str,
    state_fips: str,
    county_fips: str,
    tract_geo: dict[str, Any],
    acs_rows: list[list[str]],
    facilities: list[dict[str, Any]],
    road_nodes: list[dict[str, Any]],
    node_degree: dict[str, int],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """
    Build zone-level artifacts using the same deterministic logic as build_zone_profiles.py:
    - zones.geojson (tract geometry)
    - zone_profiles.json (per-zone rich profile)
    - zone_stats.json (dataset summary)
    """
    zones = enrich_zones(
        tract_geo=tract_geo,
        acs_rows=acs_rows,
        city=city,
        facilities=facilities,
        road_nodes=road_nodes,
        node_degree=node_degree,
    )

    zone_profiles = {
        "city": city,
        "state_fips": state_fips,
        "county_fips": county_fips,
        "zone_count": len(zones),
        "zones": zones,
    }

    facility_totals: dict[str, int] = {}
    for z in zones:
        for k, v in z["facilities"]["counts"].items():
            facility_totals[k] = facility_totals.get(k, 0) + int(v)

    zone_stats = {
        "city": city,
        "zone_count": len(zones),
        "population_total": sum(z["demographics"]["population_total"] for z in zones),
        "median_income_avg": round(
            safe_ratio(
                sum((z["demographics"]["median_household_income"] or 0.0) for z in zones),
                len(zones),
            ),
            2,
        ),
        "facility_totals": facility_totals,
    }

    return tract_geo, zone_profiles, zone_stats

def _run_city_data_fetch_job(job: dict[str, Any]) -> dict[str, Any]:
    """
    Execute one city-data fetch + preprocess job from an SQS payload.
    Returns artifact key map for DynamoDB metadata update.
    Raises on failure (so SQS redrive/DLQ behavior is preserved).
    """
    simulation_id = job["simulation_id"]
    city = job["city"]
    state = job["state"]
    logger.info(
        "job_start simulation_id=%s city=%s state=%s",
        simulation_id,
        city,
        state,
    )

    # Tracks where each artifact is stored in S3.
    artifacts: dict[str, str] = {}

    with http_client() as client:
        # 1) Geocode city/state to center + bbox.
        logger.info("step_start simulation_id=%s step=nominatim_geocode", simulation_id)
        geocode = geocode_nominatim(client, city, state)
        logger.info(
            "step_done simulation_id=%s step=nominatim_geocode lat=%s lon=%s",
            simulation_id,
            geocode.lat,
            geocode.lon,
        )
        artifacts["raw_nominatim"] = _put_json(
            simulation_id,
            "raw/nominatim_geocode.json",
            asdict(geocode),
        )

        # 2) Census geographies for center point -> state/county/place FIPS context.
        logger.info("step_start simulation_id=%s step=census_geographies", simulation_id)
        census_context = geographies_for_point(client, geocode.lon, geocode.lat)
        census_context_doc = {
            "state_fips": census_context.state_fips,
            "county_fips": census_context.county_fips,
            "place_fips": census_context.place_fips,
            "place_name": census_context.place_name,
        }
        artifacts["raw_census_geographies"] = _put_json(
            simulation_id,
            "raw/census_geographies.json",
            census_context_doc,
        )

        # 3) County-scoped tract geometry + ACS rows (full county as requested).
        state_fips, county_fips = _normalize_fips(
            census_context.state_fips, census_context.county_fips
        )
        logger.info(
            "step_done simulation_id=%s step=census_geographies state_fips=%s county_fips=%s",
            simulation_id,
            state_fips,
            county_fips,
        )

        logger.info("step_start simulation_id=%s step=fetch_tract_geojson", simulation_id)
        tract_geo = fetch_tract_geojson(client, state_fips, county_fips)
        logger.info(
            "step_done simulation_id=%s step=fetch_tract_geojson features=%s",
            simulation_id,
            len(tract_geo.get("features", [])),
        )
        artifacts["raw_tract_geojson"] = _put_json(
            simulation_id,
            "raw/census_tract_geojson.json",
            tract_geo,
        )

        logger.info("step_start simulation_id=%s step=fetch_acs_tracts", simulation_id)
        acs_rows = fetch_acs_tracts(client, state_fips, county_fips)
        logger.info(
            "step_done simulation_id=%s step=fetch_acs_tracts rows=%s",
            simulation_id,
            max(len(acs_rows) - 1, 0),
        )
        artifacts["raw_acs_tracts"] = _put_json(
            simulation_id,
            "raw/census_acs_tracts.json",
            acs_rows,
        )

        # 4) OSM/Overpass fetches using the city bbox.
        south = geocode.bbox_south
        west = geocode.bbox_west
        north = geocode.bbox_north
        east = geocode.bbox_east

        logger.info("step_start simulation_id=%s step=overpass_roads", simulation_id)
        overpass_roads_raw = query_roads(client, OVERPASS_URL, south, west, north, east)
        logger.info(
            "step_done simulation_id=%s step=overpass_roads elements=%s",
            simulation_id,
            len(overpass_roads_raw.get("elements", [])),
        )
        artifacts["raw_overpass_roads"] = _put_json(
            simulation_id,
            "raw/overpass_roads.json",
            overpass_roads_raw,
        )

        logger.info("step_start simulation_id=%s step=overpass_pois", simulation_id)
        overpass_pois_raw = query_pois(client, OVERPASS_URL, south, west, north, east, 500)
        logger.info(
            "step_done simulation_id=%s step=overpass_pois elements=%s",
            simulation_id,
            len(overpass_pois_raw.get("elements", [])),
        )
        artifacts["raw_overpass_emergency_pois"] = _put_json(
            simulation_id,
            "raw/overpass_emergency_pois.json",
            overpass_pois_raw,
        )

        logger.info("step_start simulation_id=%s step=overpass_shelters", simulation_id)
        overpass_shelters_raw = query_shelters(
            client, OVERPASS_URL, south, west, north, east, 500
        )
        logger.info(
            "step_done simulation_id=%s step=overpass_shelters elements=%s",
            simulation_id,
            len(overpass_shelters_raw.get("elements", [])),
        )
        artifacts["raw_overpass_shelter_nodes"] = _put_json(
            simulation_id,
            "raw/overpass_shelter_nodes.json",
            overpass_shelters_raw,
        )

        # 5) FEMA NSS layer 5 shelters with pagination.
        logger.info("step_start simulation_id=%s step=fema_nss_shelters", simulation_id)
        fema_shelters_raw = _fetch_fema_shelter_locations_paged(
            client, west, south, east, north
        )
        logger.info(
            "step_done simulation_id=%s step=fema_nss_shelters count=%s",
            simulation_id,
            fema_shelters_raw.get("count", 0),
        )
        artifacts["raw_fema_nss_shelters"] = _put_json(
            simulation_id,
            "raw/fema_nss_shelters.json",
            fema_shelters_raw,
        )

        # 6) Build road artifacts from raw Overpass roads.
        logger.info("step_start simulation_id=%s step=build_road_artifacts", simulation_id)
        bbox_meta = {
            "south": south,
            "west": west,
            "north": north,
            "east": east,
        }
        roads_doc, road_network_doc, road_stats_doc = build_artifacts(
            overpass_roads_raw, city, bbox_meta
        )
        logger.info(
            "step_done simulation_id=%s step=build_road_artifacts roads=%s nodes=%s intersections=%s",
            simulation_id,
            roads_doc.get("road_count", 0),
            road_network_doc.get("node_count", 0),
            road_network_doc.get("intersection_count", 0),
        )

        artifacts["processed_roads"] = _put_json(
            simulation_id,
            "processed/roads.json",
            roads_doc,
        )
        artifacts["processed_road_network"] = _put_json(
            simulation_id,
            "processed/road_network.json",
            road_network_doc,
        )
        artifacts["processed_road_stats"] = _put_json(
            simulation_id,
            "processed/road_stats.json",
            road_stats_doc,
        )

        # 7) Convert in-memory docs into /tmp files for helper loaders.
        logger.info("step_start simulation_id=%s step=prepare_zone_inputs", simulation_id)
        osm_poi_tmp = _write_tmp_json("/tmp/osm_pois.json", overpass_pois_raw)
        fema_tmp = _write_tmp_json("/tmp/fema_shelters.json", fema_shelters_raw)
        road_network_tmp = _write_tmp_json("/tmp/road_network.json", road_network_doc)

        facilities: list[dict[str, Any]] = []
        facilities.extend(load_osm_facilities(osm_poi_tmp))
        facilities.extend(load_fema_facilities(fema_tmp))
        road_nodes, node_degree = load_road_nodes(road_network_tmp)
        logger.info(
            "step_done simulation_id=%s step=prepare_zone_inputs facilities=%s road_nodes=%s",
            simulation_id,
            len(facilities),
            len(road_nodes),
        )

        # 8) Build zone outputs.
        logger.info("step_start simulation_id=%s step=build_zone_outputs", simulation_id)
        zones_geojson, zone_profiles, zone_stats = _build_zone_outputs(
            city=city,
            state_fips=state_fips,
            county_fips=county_fips,
            tract_geo=tract_geo,
            acs_rows=acs_rows,
            facilities=facilities,
            road_nodes=road_nodes,
            node_degree=node_degree,
        )

        artifacts["processed_zones_geojson"] = _put_json(
            simulation_id,
            "processed/zones.geojson",
            zones_geojson,
        )
        artifacts["processed_zone_profiles"] = _put_json(
            simulation_id,
            "processed/zone_profiles.json",
            zone_profiles,
        )
        artifacts["processed_zone_stats"] = _put_json(
            simulation_id,
            "processed/zone_stats.json",
            zone_stats,
        )
        logger.info(
            "step_done simulation_id=%s step=build_zone_outputs zones=%s population_total=%s",
            simulation_id,
            zone_profiles.get("zone_count", 0),
            zone_stats.get("population_total", 0),
        )

    logger.info(
        "job_done simulation_id=%s artifacts_written=%s",
        simulation_id,
        len(artifacts),
    )
    return artifacts

def _mark_city_data_ready(simulation_id: str, artifacts: dict[str, str]) -> None:
    """
    Mark simulation metadata as city-data-ready and store artifact pointers.
    Keeps payload small by storing S3 keys (not raw JSON blobs).
    """
    logger.info("ddb_update_start simulation_id=%s status=city_data_ready", simulation_id)
    simulation_metadata_table.update_item(
        Key={"simulation_id": simulation_id},
        UpdateExpression=(
            "SET #status = :status, "
            "city_data_fetched_at = :fetched_at, "
            "city_data_bucket = :bucket, "
            "city_data_prefix = :prefix, "
            "city_data_artifacts = :artifacts"
        ),
        ExpressionAttributeNames={
            "#status": "status",
        },
        ExpressionAttributeValues={
            ":status": "city_data_ready",
            ":fetched_at": _utc_now(),
            ":bucket": CITY_DATA_BUCKET_NAME,
            ":prefix": f"{_prefix(simulation_id)}/",
            ":artifacts": artifacts,
        },
    )
    logger.info("ddb_update_done simulation_id=%s status=city_data_ready", simulation_id)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """
    SQS entrypoint:
    - parse each message
    - run deterministic city-data pipeline
    - update simulation metadata on success
    Any exception is allowed to bubble up so SQS redrive/DLQ can handle failures.
    """
    logger.info("lambda_start record_count=%s", len(event.get("Records", [])))
    jobs = _parse_sqs_records(event)

    for job in jobs:
        simulation_id = job["simulation_id"]
        try:
            artifacts = _run_city_data_fetch_job(job)
            _mark_city_data_ready(simulation_id, artifacts)
        except Exception:
            logger.exception("job_failed simulation_id=%s", simulation_id)
            raise

    logger.info("lambda_done jobs_processed=%s", len(jobs))
    return {
        "ok": True,
        "jobs_processed": len(jobs),
    }