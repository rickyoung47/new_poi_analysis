"""Build the 2015 POI count matrix used by the revised two-stage PCA."""
from __future__ import annotations

import argparse
import gc
import json
import re
import tempfile
from collections import Counter
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
from pyrosm import OSM
from scipy.spatial import cKDTree
from shapely.geometry import Point
from driving_time import TIME_LIMIT_SECONDS, assign_travel_times, connector_seconds

ROOT = Path(__file__).resolve().parents[1]
POI_PATH = ROOT / "data" / "poi-osm" / "gis_osm_pois_free_1.shp"
PARK_PATH = ROOT / "data" / "DAM_DAN" / "DAM_DAN.shp"
OUTPUT = ROOT / "dist" / "data" / "pca-facility-counts.json"
PBF_URL = "https://download.geofabrik.de/asia/south-korea-latest.osm.pbf"
# Life-sphere labels are metadata; accessibility counts use the estimated
# 20-minute driving-time threshold defined in driving_time.py.
FACILITIES = [
    ("housing", "주거시설", "공동주택 및 기숙사", "중생활권"),
    ("bus_stop", "교통시설", "버스정류장", "근린생활권"),
    ("ktx_station", "교통시설", "KTX 고속철도역", "대생활권"),
    ("subway_station", "교통시설", "지하철역", "중생활권"),
    ("railway_station", "교통시설", "철도역", "중생활권"),
    ("parking", "교통시설", "주차장", "근린생활권"),
    ("elementary_school", "교육시설", "초등학교", "소생활권"),
    ("middle_school", "교육시설", "중학교", "소생활권"),
    ("high_school", "교육시설", "고등학교", "소생활권"),
    ("childcare", "보육시설", "어린이집", "소생활권"),
    ("kindergarten", "보육시설", "유치원", "소생활권"),
    ("convenience", "상업시설", "편의점", "소생활권"),
    ("large_mart", "상업시설", "대형마트", "중생활권"),
    ("department_store", "상업시설", "백화점", "대생활권"),
    ("clinic", "의료시설", "병·의원", "중생활권"),
    ("emergency_medical", "의료시설", "응급의료시설", None),
    ("health_center", "의료시설", "보건소", "소생활권"),
    ("general_hospital", "의료시설", "종합병원", "대생활권"),
    ("park", "공원시설", "공원", "소생활권"),
    ("playground", "공원시설", "어린이 놀이터", "근린생활권"),
    ("child_welfare", "복지시설", "어린이 복지시설", "소생활권"),
    ("women_welfare", "복지시설", "여성 복지시설", "소생활권"),
    ("elderly_welfare", "복지시설", "노인 복지시설", "소생활권"),
    ("disabled_welfare", "복지시설", "장애인 복지시설", "소생활권"),
    ("public_library", "문화·체육시설", "공공도서관", "소생활권"),
    ("sports", "문화·체육시설", "체육시설", "소생활권"),
    ("cafe", "문화·체육시설", "커피전문점", "소생활권"),
    ("cinema", "문화·체육시설", "영화관", "소생활권"),
]
FACILITY_KEYS = [item[0] for item in FACILITIES]

SCHOOL_PATTERNS = {
    "elementary_school": re.compile(r"초등|초교|국민학교|elementary(?:\s+school)?", re.I),
    "middle_school": re.compile(r"중학교|중학|중교|junior[ -]?high|middle\s+school", re.I),
    "high_school": re.compile(r"고등|고교|여고|남고|high\s+school", re.I),
}
DAYCARE_PATTERN = re.compile(r"어린이집|보육원|day[ -]?care|child[ -]?care|childcare", re.I)
KINDERGARTEN_PATTERN = re.compile(r"유치원|kindergarten", re.I)
EMERGENCY_PATTERN = re.compile(r"응급|emergency", re.I)
HEALTH_CENTER_PATTERN = re.compile(r"보건소|보건지소|public health center", re.I)
GENERAL_HOSPITAL_PATTERN = re.compile(
    r"종합병원|상급종합병원|대학병원|university hospital|general hospital|tertiary hospital|medical center",
    re.I,
)
WELFARE_PATTERNS = {
    "child_welfare": re.compile(r"아동.*복지|어린이.*복지|아동센터|children?.{0,12}welfare", re.I),
    "women_welfare": re.compile(r"여성.*복지|여성회관|여성.*센터|women.{0,12}welfare", re.I),
    "elderly_welfare": re.compile(r"노인.*복지|노인회관|경로당|노인센터|senior.{0,12}(?:welfare|center)|elderly.{0,12}welfare", re.I),
    "disabled_welfare": re.compile(r"장애인.*복지|장애인.*센터|장애인회관|disabled.{0,12}(?:welfare|center)|disability.{0,12}center", re.I),
}


def classify_poi(row) -> str | None:
    """Return one requested facility type using only fclass/name in the POI file."""
    cls = str(row.get("fclass", "")).strip().lower()
    name = str(row.get("name", "") or "")

    # A named dormitory can be recognized. The POI layer has no comprehensive
    # residential-building class, so apartments remain unclassified.
    if cls in {"apartments", "apartment", "dormitory", "residential"}:
        return "housing"
    if re.search(r"기숙사|dormitory", name, re.I) and cls in {"school", "university", "college", "guesthouse", "hostel", "public_building"}:
        return "housing"

    # The data source contains no such fclasses today. Keep explicit rules for
    # them so a future refresh can use real source classes, never infer stations
    # from unrelated rows such as fclass=shelter.
    if cls in {"bus_stop", "bus_station"}:
        return "bus_stop"
    if cls == "parking":
        return "parking"
    if cls in {"station", "railway_station", "subway_station", "high_speed_rail_station"}:
        if cls == "high_speed_rail_station" or re.search(r"KTX|SRT|고속철도|high[ -]?speed", name, re.I):
            return "ktx_station"
        if cls == "subway_station" or re.search(r"지하철|subway|metro", name, re.I):
            return "subway_station"
        if cls in {"station", "railway_station"}:
            return "railway_station"

    if cls == "school":
        matches = [key for key, pattern in SCHOOL_PATTERNS.items() if pattern.search(name)]
        return matches[0] if len(matches) == 1 else None

    if cls == "kindergarten":
        is_daycare = bool(DAYCARE_PATTERN.search(name))
        is_kindergarten = bool(KINDERGARTEN_PATTERN.search(name))
        if is_daycare != is_kindergarten:
            return "childcare" if is_daycare else "kindergarten"
        return None

    direct_classes = {
        "convenience": "convenience",
        "supermarket": "large_mart",
        "department_store": "department_store",
        "park": "park",
        "playground": "playground",
        "library": "public_library",
        "sports_centre": "sports",
        "pitch": "sports",
        "swimming_pool": "sports",
        "stadium": "sports",
        "golf_course": "sports",
        "track": "sports",
        "cafe": "cafe",
        "cinema": "cinema",
    }
    if cls in direct_classes:
        return direct_classes[cls]

    if cls in {"hospital", "clinic", "doctors", "dentist"}:
        if HEALTH_CENTER_PATTERN.search(name):
            return "health_center"
        if EMERGENCY_PATTERN.search(name):
            return "emergency_medical"
        if GENERAL_HOSPITAL_PATTERN.search(name):
            return "general_hospital"
        return "clinic"

    if HEALTH_CENTER_PATTERN.search(name) and cls in {"public_building", "community_centre"}:
        return "health_center"

    if cls in {"public_building", "community_centre"}:
        for key, pattern in WELFARE_PATTERNS.items():
            if pattern.search(name):
                return key

    return None


def park_display_name(park, park_id: str) -> str:
    value = park.get("DAN_NAME", park_id)
    if value is None or str(value).strip().lower() in {"", "nan", "none"}:
        return park_id
    return str(value)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--osm-pbf",
        type=Path,
        default=Path(tempfile.gettempdir()) / "south-korea-latest.osm.pbf",
        help="Road-network PBF used to estimate driving time from OSM speed tags",
    )
    args = parser.parse_args()
    pbf = args.osm_pbf
    if not pbf.exists():
        raise FileNotFoundError(f"Road-network PBF is required for estimated 20-minute counts: {pbf}")

    parks = gpd.read_file(PARK_PATH, encoding="cp949")
    parks["geometry"] = parks.geometry.make_valid().simplify(60, preserve_topology=True)
    parks = parks.to_crs("EPSG:4326")
    pois = gpd.read_file(POI_PATH)
    if pois.crs is None:
        raise ValueError("The specified 2015 POI layer has no CRS")
    pois = pois.to_crs("EPSG:4326")
    pois["facility"] = pois.apply(classify_poi, axis=1)

    source_rows_by_facility = Counter(pois.loc[pois.facility.notna(), "facility"].tolist())
    unclassified = {
        "school_grade_unknown_or_ambiguous": int(
            pois.fclass.eq("school").sum() - sum(source_rows_by_facility[k] for k in SCHOOL_PATTERNS)
        ),
        "childcare_kindergarten_unknown_or_ambiguous": int(
            pois.fclass.eq("kindergarten").sum()
            - source_rows_by_facility["childcare"]
            - source_rows_by_facility["kindergarten"]
        ),
        "shelter_rows_not_treated_as_transport_facilities": int(pois.fclass.eq("shelter").sum()),
        "apartment_rows_unavailable_from_poi_layer": int(
            pois.fclass.isin({"apartments", "apartment", "residential"}).sum()
        ),
    }

    parks["_lon"] = gpd.GeoSeries(parks.geometry.representative_point(), crs="EPSG:4326").x.to_numpy()
    parks["_lat"] = gpd.GeoSeries(parks.geometry.representative_point(), crs="EPSG:4326").y.to_numpy()
    parks["_grid_lon"] = np.floor(parks._lon / 0.5).astype(int)
    parks["_grid_lat"] = np.floor(parks._lat / 0.5).astype(int)

    counts_by_park: dict[str, dict[str, int]] = {}
    park_names: dict[str, str] = {}
    groups = list(parks.groupby(["_grid_lon", "_grid_lat"], sort=False))
    print(f"Counting {len(pois.loc[pois.facility.notna()]):,} classified POIs for {len(parks):,} parks", flush=True)
    completed = 0

    for (grid_lon, grid_lat), park_group in groups:
        minx, maxx = grid_lon * 0.5 - 0.4, (grid_lon + 1) * 0.5 + 0.4
        miny, maxy = grid_lat * 0.5 - 0.3, (grid_lat + 1) * 0.5 + 0.3
        local_pois = pois.loc[
            pois.facility.notna()
            & pois.geometry.x.between(minx, maxx)
            & pois.geometry.y.between(miny, maxy)
        ]

        if local_pois.empty:
            for _, park in park_group.iterrows():
                pid = str(park["DAN_ID"])
                counts_by_park[pid] = {key: 0 for key in FACILITY_KEYS}
                park_names[pid] = park_display_name(park, pid)
            completed += len(park_group)
            continue

        print(f"Loading road window for parks {completed + 1:,}-{completed + len(park_group):,}/{len(parks):,}", flush=True)
        osm = OSM(str(pbf), bounding_box=[minx, miny, maxx, maxy], keep_node_info=False, workers=2, progress=False)
        nodes, edges = osm.get_network(
            network_type="driving",
            nodes=True,
            tags_to_keep=["highway", "oneway", "access", "maxspeed"],
        )
        if len(nodes) == 0 or len(edges) == 0:
            graph = None
        else:
            graph = OSM.to_graph(nodes, edges, graph_type="networkx", network_type="driving", simplify=True, retain_all=True)
            assign_travel_times(graph)
        del nodes, edges, osm
        gc.collect()

        if graph is None or graph.number_of_nodes() == 0:
            for _, park in park_group.iterrows():
                pid = str(park["DAN_ID"])
                counts_by_park[pid] = {key: 0 for key in FACILITY_KEYS}
                park_names[pid] = park_display_name(park, pid)
            completed += len(park_group)
            continue

        node_ids = list(graph.nodes)
        node_points = gpd.GeoDataFrame(
            {"node": node_ids},
            geometry=[
                Point(graph.nodes[node].get("x", graph.nodes[node].get("lon")), graph.nodes[node].get("y", graph.nodes[node].get("lat")))
                for node in node_ids
            ],
            crs="EPSG:4326",
        )
        node_projected = node_points.to_crs("EPSG:5186")
        node_xy = np.column_stack([node_projected.geometry.x, node_projected.geometry.y])
        node_tree = cKDTree(node_xy)

        poi_projected = local_pois.to_crs("EPSG:5186")
        poi_xy = np.column_stack([poi_projected.geometry.x, poi_projected.geometry.y])
        poi_connector, poi_node_indexes = node_tree.query(poi_xy, workers=-1)
        poi_nodes = np.asarray(node_ids, dtype=object)[poi_node_indexes]
        poi_types = local_pois.facility.to_numpy()
        poi_indexes_by_node: dict[object, list[int]] = {}
        for poi_index, node in enumerate(poi_nodes):
            poi_indexes_by_node.setdefault(node, []).append(poi_index)

        local_park_points = gpd.GeoSeries(park_group.geometry.representative_point(), crs="EPSG:4326").to_crs("EPSG:5186")
        park_xy = np.column_stack([local_park_points.x, local_park_points.y])
        park_connector, park_node_indexes = node_tree.query(park_xy, workers=-1)
        start_nodes = np.asarray(node_ids, dtype=object)[park_node_indexes]

        for i, (_, park) in enumerate(park_group.iterrows()):
            reachable = nx.single_source_dijkstra_path_length(
                graph,
                start_nodes[i],
                cutoff=max(0, TIME_LIMIT_SECONDS - connector_seconds(park_connector[i])),
                weight="travel_time",
            )
            facility_counts = {key: 0 for key in FACILITY_KEYS}
            for node, network_distance in reachable.items():
                for poi_index in poi_indexes_by_node.get(node, []):
                    if connector_seconds(park_connector[i]) + network_distance + connector_seconds(poi_connector[poi_index]) <= TIME_LIMIT_SECONDS:
                        facility_counts[poi_types[poi_index]] += 1
            pid = str(park["DAN_ID"])
            counts_by_park[pid] = facility_counts
            park_names[pid] = park_display_name(park, pid)

        completed += len(park_group)
        print(f"Counted {completed:,}/{len(parks):,} parks", flush=True)
        del graph, node_points, node_projected, node_tree, poi_projected, poi_xy, poi_connector, poi_nodes, poi_types, poi_indexes_by_node
        del park_xy, park_connector, start_nodes
        gc.collect()

    facility_definitions = []
    for key, category, name, life_sphere in FACILITIES:
        source_rows = int(source_rows_by_facility[key])
        availability = "분류 가능" if source_rows else "미분류"
        note = ""
        if key == "housing":
            note = "기숙사라고 이름에 명시된 POI만 인식; 공동주택 전용 POI 분류는 없음"
            if source_rows:
                availability = "부분 분류"
        if key == "public_library":
            note = "원자료에서 도서관은 구분되나 공공·민간 구분은 없음"
            if source_rows:
                availability = "부분 분류"
        if source_rows == 0:
            note = "지정 POI 자료에 이 시설을 식별할 전용 분류값이나 명시적 이름이 없어 미분류"
            if key in {"bus_stop", "ktx_station", "subway_station", "railway_station", "parking"}:
                note += "; shelter 등 다른 시설분류에서 교통시설을 추정하지 않음"
        elif not note:
            note = "지정 POI 자료의 분류값 또는 명시적 시설 이름으로 구분"
        facility_definitions.append(
            {
                "id": key,
                "category": category,
                "name": name,
                "life_sphere": life_sphere,
                "source_rows": source_rows,
                "source_status": availability,
                "source_note": note,
            }
        )

    result = {
        "source": {
            "year": 2015,
            "poi_file": "data/poi-osm/gis_osm_pois_free_1.shp",
            "poi_rows": int(len(pois)),
            "poi_fields_used": ["fclass", "name", "geometry"],
            "travel_time_limit_seconds": TIME_LIMIT_SECONDS,
            "distance_method": "대표점·POI 도로 연결구간은 30km/h, OSM maxspeed 우선 및 도로등급별 기본속도로 추정한 차량 주행시간 합계가 20분 이내인 POI 집계",
            "road_network": "Geofabrik South Korea latest OSM driving network; estimated travel time, no live traffic",
            "poi_snapshot_rule": "주어진 POI Shapefile만 사용; 최신 POI를 PCA 시설자료로 사용하지 않음",
            "life_sphere_rule": "생활권 표시는 요청 분류 메타데이터이며, 차량 접근권은 추정 주행시간 20분으로 별도 적용",
        },
        "facilities": facility_definitions,
        "classified_source_rows": {key: int(source_rows_by_facility[key]) for key in FACILITY_KEYS},
        "unclassified_source_rows": unclassified,
        "parks": {
            pid: {"name": park_names[pid], "counts": counts_by_park[pid]}
            for pid in counts_by_park
        },
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote 2015 POI PCA counts for {len(counts_by_park):,} parks to {OUTPUT}", flush=True)


if __name__ == "__main__":
    main()
