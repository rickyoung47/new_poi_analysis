"""Rebuild 2015-2024 national-park counts from their original OSM sources."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import geopandas as gpd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_boundary_counts as boundary  # noqa: E402
import build_national_osm_boundary_counts as osm_2024  # noqa: E402

OUTPUT_2015 = ROOT / "dist" / "data" / "national-pca-2015-boundary-facility-counts.json"
OUTPUT_2024 = ROOT / "dist" / "data" / "national-pca-2024-boundary-facility-counts.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--osm-pbf", type=Path, required=True, help="Geofabrik South Korea 2024-01-01 OSM extract")
    parser.add_argument("--source-url", default="https://download.geofabrik.de/asia/south-korea-240101.osm.pbf")
    args = parser.parse_args()
    pbf = args.osm_pbf.expanduser().resolve()
    if not pbf.is_file():
        raise FileNotFoundError(pbf)

    old_pois, old_source = boundary._load_2015()
    print(f"Loaded {len(old_pois):,} 2015 POIs", flush=True)
    current_pois, current_source, _ = osm_2024._load_osm_pois(
        pbf, "2024", args.source_url, "2024-01-01"
    )
    print(f"Loaded {len(current_pois):,} 2024 OSM POIs", flush=True)

    parks = gpd.read_file(
        boundary.PARK_PATH, columns=["DAN_ID", "DAN_NAME", "DANJI_TYPE"]
    ).to_crs("EPSG:4326")
    parks["DAN_ID"] = parks.DAN_ID.astype(str)
    parks = parks.loc[parks.DANJI_TYPE.astype(str) == "1"].reset_index(drop=True)
    if len(parks) != 65:
        raise ValueError(f"Expected 65 national parks, found {len(parks)}")

    boundary_lon, boundary_lat, boundary_park_indexes = boundary._sample_boundary_points(parks)
    old_counts, current_counts, old_internal, current_internal = boundary._route_and_count(
        parks, boundary_lon, boundary_lat, boundary_park_indexes,
        old_pois, current_pois, pbf,
    )
    for output, source, counts, internal in (
        (OUTPUT_2015, old_source, old_counts, old_internal),
        (OUTPUT_2024, current_source, current_counts, current_internal),
    ):
        source["road_network"] = "Geofabrik South Korea OSM driving network (2024-01-01; estimated travel time)"
        boundary._write_counts(output, source, parks, counts, internal)
        result = json.loads(output.read_text(encoding="utf-8"))
        result["source"].update({
            "park_selection": "DANJI_TYPE=1 (65 national industrial parks)",
            "travel_time_model": "OSM maxspeed first; road-class defaults otherwise; access connectors at 30 km/h; no live traffic",
            "osm_extract_date": current_source["osm_extract_date"],
            "osm_source_url": args.source_url,
        })
        if source["year"] == 2015:
            result["source"]["poi_year"] = 2015
            result["source"]["road_network_year"] = 2024
        output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"Wrote {output}", flush=True)


if __name__ == "__main__":
    main()
