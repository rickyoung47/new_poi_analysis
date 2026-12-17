"""Count classified POIs inside each national industrial-park boundary."""
from __future__ import annotations

import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

import geopandas as gpd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_boundary_counts as boundary  # noqa: E402
import build_national_osm_boundary_counts as osm_source  # noqa: E402
import build_pca_counts as old_source  # noqa: E402

COUNTS_2015 = ROOT / "dist" / "data" / "national-pca-2015-boundary-facility-counts.json"
COUNTS_2024 = ROOT / "dist" / "data" / "national-pca-2024-boundary-facility-counts.json"
OUTPUT = ROOT / "dist" / "data" / "national-pca-internal-facility-counts-2015-2024.json"
PARK_PATH = ROOT / "data" / "DAM_DAN" / "DAM_DAN.shp"
DEFAULT_PBF = Path(tempfile.gettempdir()) / "south-korea-240101.osm.pbf"


def _internal_by_park(parks: gpd.GeoDataFrame, pois: gpd.GeoDataFrame) -> dict[str, dict]:
    parks = parks.reset_index(drop=True).copy()
    pois = pois.to_crs("EPSG:4326")
    lon = pois.geometry.x.to_numpy()
    lat = pois.geometry.y.to_numpy()
    positions_by_park = boundary._internal_positions_by_park(parks, pois, lon, lat)
    result = {}
    for index, park in parks.iterrows():
        park_id = str(park["DAN_ID"])
        positions = positions_by_park[int(index)]
        counts = Counter(pois.iloc[positions]["facility"].astype(str).tolist())
        result[park_id] = {
            "name": str(park["DAN_NAME"]),
            "counts": {key: int(counts.get(key, 0)) for key in boundary.FACILITY_KEYS},
            "total": int(sum(counts.values())),
        }
    return result


def _verify_source_totals(year: str, source: dict, existing: dict) -> None:
    expected = {str(key): int(value) for key, value in existing["source"].get("facility_source_rows", {}).items()}
    actual = {str(key): int(value) for key, value in source.get("facility_source_rows", {}).items()}
    if expected and expected != actual:
        differences = {
            key: {"existing": expected.get(key, 0), "reloaded": actual.get(key, 0)}
            for key in sorted(set(expected) | set(actual))
            if expected.get(key, 0) != actual.get(key, 0)
        }
        raise ValueError(f"{year} POI classification totals differ from the app input: {differences}")


def build_result(pbf: Path = DEFAULT_PBF) -> dict:
    if not pbf.exists():
        raise FileNotFoundError(f"South Korea OSM PBF was not found: {pbf}")

    raw_2015 = json.loads(COUNTS_2015.read_text(encoding="utf-8"))
    raw_2024 = json.loads(COUNTS_2024.read_text(encoding="utf-8"))
    pois_2015, source_2015 = boundary._load_2015()
    pois_2024, source_2024, _ = osm_source._load_osm_pois(
        pbf,
        "2024",
        str(raw_2024["source"].get("osm_source_url") or "https://download.geofabrik.de/asia/south-korea-240101.osm.pbf"),
        str(raw_2024["source"].get("osm_extract_date") or "2024-01-01"),
    )

    expected_md5 = raw_2024["source"].get("osm_md5")
    if expected_md5 and source_2024.get("osm_md5") != expected_md5:
        raise ValueError(
            f"OSM snapshot checksum differs: expected {expected_md5}, found {source_2024.get('osm_md5')}"
        )
    _verify_source_totals("2015", source_2015, raw_2015)
    _verify_source_totals("2024", source_2024, raw_2024)

    parks = gpd.read_file(PARK_PATH, columns=["DAN_ID", "DAN_NAME", "DANJI_TYPE"]).to_crs("EPSG:4326")
    parks["DAN_ID"] = parks.DAN_ID.astype(str)
    parks = parks.loc[parks.DANJI_TYPE.astype(str) == "1"].reset_index(drop=True)
    if len(parks) != 65 or parks.DAN_ID.duplicated().any():
        raise ValueError(f"Expected 65 uniquely identified national parks, found {len(parks)}")

    parks_2015 = _internal_by_park(parks, pois_2015)
    parks_2024 = _internal_by_park(parks, pois_2024)

    # The previous boundary files kept this same classified interior total separately.
    # Confirm that the new type-level polygon counts reproduce it park by park.
    for year, calculated, existing in (
        ("2015", parks_2015, raw_2015),
        ("2024", parks_2024, raw_2024),
    ):
        mismatches = []
        for park_id in calculated:
            expected_total = int(existing["parks"][park_id].get("internal_facility_count", 0))
            found_total = calculated[park_id]["total"]
            if expected_total != found_total:
                mismatches.append({"park_id": park_id, "existing": expected_total, "recounted": found_total})
        if mismatches:
            raise ValueError(f"{year} interior totals do not match the existing boundary counts: {mismatches[:10]}")

    return {
        "source": {
            "park_boundary_file": "data/DAM_DAN/DAM_DAN.shp",
            "park_type_filter": "DANJI_TYPE=1 (65 national industrial parks)",
            "point_rule": "Classified POI representative points covered by each park polygon (Shapely covers predicate)",
            "facility_taxonomy": "The app's existing 28 facility IDs and 2015/2024 classification rules",
            "years": {
                "2015": {
                    "poi_file": source_2015.get("poi_file"),
                    "poi_rows": source_2015.get("poi_rows"),
                },
                "2024": {
                    "poi_file": source_2024.get("poi_file"),
                    "poi_rows": source_2024.get("poi_rows"),
                    "osm_extract_date": source_2024.get("osm_extract_date"),
                    "osm_source_url": source_2024.get("osm_source_url"),
                    "osm_md5": source_2024.get("osm_md5"),
                },
            },
        },
        "facility_ids": list(boundary.FACILITY_KEYS),
        "parks": {"2015": parks_2015, "2024": parks_2024},
    }


def main() -> None:
    result = build_result()
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        "Counted interior facilities for 65 national parks: "
        f"2015={sum(row['total'] for row in result['parks']['2015'].values()):,}, "
        f"2024={sum(row['total'] for row in result['parks']['2024'].values()):,}"
    )
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
