"""Build a national-park boundary count matrix from a Geofabrik OSM extract."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

import geopandas as gpd
from pyrosm import OSM

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_boundary_counts as boundary  # noqa: E402
import build_pca_counts as osm_2015  # noqa: E402

DEFAULT_PBF = Path(tempfile.gettempdir()) / "south-korea-latest.osm.pbf"
DEFAULT_OUTPUT = ROOT / "dist" / "data" / "national-pca2-boundary-facility-counts.json"
OSM_URL = "https://download.geofabrik.de/asia/south-korea-latest.osm.pbf"
FACILITY_REFERENCE = ROOT / "dist" / "data" / "pca2-facility-counts.json"

CUSTOM_FILTER = {
    "amenity": [
        "ambulance_station", "bus_station", "cafe", "childcare", "cinema", "clinic",
        "community_centre", "dentist", "doctors", "hospital", "kindergarten", "library",
        "parking", "public_building", "school", "social_facility",
    ],
    "shop": ["convenience", "department_store", "supermarket"],
    "leisure": [
        "fitness_centre", "golf_course", "park", "pitch", "playground", "sports_centre",
        "stadium", "swimming_pool", "track",
    ],
    "railway": ["station", "halt", "tram_stop"],
    "highway": ["bus_stop"],
    "public_transport": ["station"],
    "healthcare": ["centre", "clinic", "dentist", "doctor", "emergency", "hospital"],
    "social_facility": True,
    "building": ["apartments", "dormitory", "residential"],
    "emergency": ["ambulance_station", "ambulance_service"],
}
OSM_TAGS = [
    "name", "amenity", "shop", "leisure", "railway", "station", "highway",
    "public_transport", "healthcare", "social_facility", "social_facility:for",
    "building", "emergency", "sport", "subway", "highspeed",
]

SOCIAL_FOR_FACILITIES = {
    "child": "child_welfare",
    "children": "child_welfare",
    "youth": "child_welfare",
    "women": "women_welfare",
    "female": "women_welfare",
    "senior": "elderly_welfare",
    "seniors": "elderly_welfare",
    "elderly": "elderly_welfare",
    "older": "elderly_welfare",
    "disabled": "disabled_welfare",
    "disability": "disabled_welfare",
}


def _value(row, key: str) -> str:
    value = row.get(key)
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"", "nan", "none"} else text


def _social_facility_category(row, name: str) -> str | None:
    name_match = osm_2015.classify_poi({"fclass": "community_centre", "name": name})
    if name_match in {"child_welfare", "women_welfare", "elderly_welfare", "disabled_welfare"}:
        return name_match
    values = set(re.split(r"[;,|\s]+", _value(row, "social_facility:for").lower()))
    matches = {category for value, category in SOCIAL_FOR_FACILITIES.items() if value in values}
    return matches.pop() if len(matches) == 1 else None


def classify_osm_poi(row) -> str | None:
    """Map current OSM tags to the app's existing 28 facility identifiers."""
    name = _value(row, "name")
    amenity = _value(row, "amenity").lower()
    shop = _value(row, "shop").lower()
    leisure = _value(row, "leisure").lower()
    railway = _value(row, "railway").lower()
    station = _value(row, "station").lower()
    public_transport = _value(row, "public_transport").lower()
    healthcare = _value(row, "healthcare").lower()
    building = _value(row, "building").lower()
    emergency = _value(row, "emergency").lower()
    social_facility = _value(row, "social_facility").lower()

    if social_facility or amenity == "social_facility":
        category = _social_facility_category(row, name)
        if category:
            return category
        return osm_2015.classify_poi({"fclass": "community_centre", "name": name})

    if amenity == "childcare":
        return "childcare"
    if amenity == "ambulance_station" or emergency in {"ambulance_station", "ambulance_service"}:
        return "emergency_medical"
    if healthcare == "emergency":
        return "emergency_medical"

    if building in {"apartments", "residential"}:
        return osm_2015.classify_poi({"fclass": "apartments", "name": name})
    if building == "dormitory":
        return osm_2015.classify_poi({"fclass": "dormitory", "name": name})

    if station in {"subway", "light_rail", "monorail"}:
        return "subway_station"
    if station in {"high_speed", "highspeed"} or _value(row, "highspeed").lower() == "yes":
        return "ktx_station"
    if amenity == "bus_station" or _value(row, "highway").lower() == "bus_stop":
        return "bus_stop"

    fclass = ""
    if amenity in {
        "cafe", "cinema", "clinic", "community_centre", "dentist", "doctors", "hospital",
        "kindergarten", "library", "parking", "public_building", "school",
    }:
        fclass = amenity
    elif shop in {"convenience", "department_store", "supermarket"}:
        fclass = shop
    elif leisure in {
        "fitness_centre", "golf_course", "park", "pitch", "playground", "sports_centre",
        "stadium", "swimming_pool", "track",
    }:
        fclass = "sports_centre" if leisure == "fitness_centre" else leisure
    elif healthcare in {"clinic", "dentist", "doctor", "hospital", "centre"}:
        fclass = {"doctor": "doctors", "centre": "community_centre"}.get(healthcare, healthcare)
    elif railway in {"station", "halt", "tram_stop"} or public_transport == "station":
        fclass = "station"

    if not fclass:
        return None
    return osm_2015.classify_poi({"fclass": fclass, "name": name})


def _md5(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _load_osm_pois(pbf: Path, year: str, source_url: str, snapshot_date: str | None) -> tuple[gpd.GeoDataFrame, dict, int]:
    print(f"Extracting POIs from the South Korea OSM snapshot for {year}", flush=True)
    osm = OSM(str(pbf))
    pois = osm.get_pois(custom_filter=CUSTOM_FILTER, tags_to_keep=OSM_TAGS)
    if pois.crs is None:
        raise ValueError("The OSM POI layer has no CRS")
    duplicate_count = 0
    if {"id", "osm_type"}.issubset(pois.columns):
        duplicate_mask = pois.duplicated(subset=["osm_type", "id"])
        duplicate_count = int(duplicate_mask.sum())
        pois = pois.loc[~duplicate_mask].copy()
    pois["facility"] = pois.apply(classify_osm_poi, axis=1)
    classified = pois.loc[pois.facility.notna()].copy()
    source_counts = Counter(classified.facility.tolist())
    classified["geometry"] = classified.geometry.representative_point()
    classified = classified[["facility", "geometry"]].reset_index(drop=True).to_crs("EPSG:4326")

    reference = json.loads(FACILITY_REFERENCE.read_text(encoding="utf-8"))
    facilities = []
    for source_facility in reference["facilities"]:
        facility = dict(source_facility)
        key = facility["id"]
        count = int(source_counts.get(key, 0))
        facility["source_rows"] = count
        facility["source_status"] = "분류 가능" if count else "미분류"
        facility["source_note"] = (
            f"{year} OSM POI 태그를 기존 시설 종류에 매핑; 세부 유형은 기존 fclass·명칭 구분 규칙 적용"
            if count else f"{year} OSM 스냅샷에서 해당 시설 종류를 구분할 POI를 찾지 못함"
        )
        facilities.append(facility)

    if snapshot_date:
        extracted_at = datetime.fromisoformat(snapshot_date).date().isoformat()
    else:
        date_match = re.search(r"-(\d{6})\.osm\.pbf$", pbf.name)
        extracted_at = (
            datetime.strptime("20" + date_match.group(1), "%Y%m%d").date().isoformat()
            if date_match
            else datetime.fromtimestamp(pbf.stat().st_mtime).date().isoformat()
        )
    metadata = {
        "year": year,
        "poi_file": f"{pbf.name} (Geofabrik OSM extract)",
        "poi_root": source_url,
        "poi_files": [pbf.name],
        "poi_file_count": 1,
        "poi_rows": int(len(classified)),
        "poi_fields_used": OSM_TAGS + ["geometry"],
        "poi_classification_workbook": "OSM tags mapped to the existing 28 facility types; fclass/name rules retained",
        "poi_selected_date_min": None,
        "poi_selected_date_max": None,
        "facility_source_rows": {key: int(source_counts.get(key, 0)) for key in boundary.FACILITY_KEYS},
        "facilities": facilities,
        "osm_extract_date": extracted_at,
        "osm_md5": _md5(pbf),
        "osm_source_url": source_url,
        "road_network": f"Geofabrik South Korea OSM driving network ({extracted_at}; distance calculation)",
        "poi_rows_before_deduplication": int(len(pois) + duplicate_count),
        "duplicate_osm_elements_removed": duplicate_count,
        "selected_osm_candidates_unclassified": int(pois.facility.isna().sum()),
    }
    print(f"  Extracted {len(pois):,} candidates; classified {len(classified):,} POIs", flush=True)
    return classified, metadata, int(len(pois))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--osm-pbf", type=Path, default=DEFAULT_PBF)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--year", default="latest", help="Label for this OSM snapshot, such as 2024 or 2025")
    parser.add_argument("--source-url", default=OSM_URL, help="Source URL recorded in the output metadata")
    parser.add_argument("--snapshot-date", help="Exact OSM extract date (YYYY-MM-DD); inferred from the filename if omitted")
    args = parser.parse_args()
    pbf = args.osm_pbf.expanduser().resolve()
    if not pbf.exists():
        raise FileNotFoundError(f"South Korea OSM PBF was not found: {pbf}")

    pois, source, _ = _load_osm_pois(pbf, str(args.year), args.source_url, args.snapshot_date)
    parks = gpd.read_file(
        boundary.PARK_PATH, columns=["DAN_ID", "DAN_NAME", "DANJI_TYPE"]
    ).to_crs("EPSG:4326")
    parks["DAN_ID"] = parks.DAN_ID.astype(str)
    parks = parks.loc[parks.DANJI_TYPE.astype(str) == "1"].reset_index(drop=True)
    if len(parks) != 65:
        raise ValueError(f"Expected 65 national parks, found {len(parks)}")

    boundary_lon, boundary_lat, boundary_park_indexes = boundary._sample_boundary_points(parks)
    empty_pois = pois.iloc[0:0].copy()
    _, counts, _, internal_counts = boundary._route_and_count(
        parks, boundary_lon, boundary_lat, boundary_park_indexes, empty_pois, pois, pbf
    )
    boundary._write_counts(args.output, source, parks, counts, internal_counts)
    result = json.loads(args.output.read_text(encoding="utf-8"))
    result["source"].update(
        {
            "park_selection": "DANJI_TYPE=1 (65 national industrial parks)",
            "osm_extract_date": source["osm_extract_date"],
            "osm_md5": source["osm_md5"],
            "osm_source_url": args.source_url,
            "poi_rows_before_deduplication": source["poi_rows_before_deduplication"],
            "duplicate_osm_elements_removed": source["duplicate_osm_elements_removed"],
            "selected_osm_candidates_unclassified": source["selected_osm_candidates_unclassified"],
        }
    )
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"Wrote {len(parks)} national parks, {len(boundary.FACILITY_KEYS)} facility columns to {args.output}",
        flush=True,
    )


if __name__ == "__main__":
    main()
