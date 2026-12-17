"""Build latest-POI estimated 20-minute driving-time counts for the second PCA page."""
from __future__ import annotations

import argparse
import bisect
import gc
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import pyogrio
from pyrosm import OSM
from scipy.spatial import cKDTree
from shapely.geometry import Point
from driving_time import TIME_LIMIT_SECONDS, assign_travel_times, connector_seconds

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POI_ROOT = ROOT.parent / "zoning" / "indcluster data" / "POI"
PARK_GEOJSON = ROOT / "dist" / "data" / "industrial-parks.geo.json"
OUTPUT = ROOT / "dist" / "data" / "pca2-facility-counts.json"
DEFAULT_PBF = Path.home() / "AppData" / "Local" / "Temp" / "south-korea-latest.osm.pbf"

# The source workbook TN_ASORTCL_v.1.4.xlsx maps poi_cl_dc to these labels.
# Facility categories without a dedicated source class are matched only by
# their explicit Korean names, as recorded in poi_nm.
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
FACILITY_INDEX = {key: index for index, key in enumerate(FACILITY_KEYS)}

SCHOOL_CODES = {
    "elementary_school": {"103001021300"},
    "middle_school": {
        "103001021200", "103001021201", "103001021202", "103001021203", "103001021204",
        "103001090400", "103001090600",
    },
    "high_school": {
        "103001021100", "103001021101", "103001021102", "103001021103", "103001021104",
        "103001021105", "103001090300", "103001090500", "103001170500", "103001180200",
        "103001180300", "103001180400",
    },
}
CARE_CODES = {f"20316101{i:04d}" for i in range(100, 800, 100)}
CLINIC_CODES = {
    "203156000000", "203156020100", "203156030100", "203156030200", "203156040000", "203156040100",
    "203156050000", "203156050100", "203156060000", "203156060100", "203156080000",
    "203157010000", "203157020000", "203157020100", "203157030000", "203157030100",
    "203157040000", "203157040100", "203157050000", "203157060000", "203157070000",
    "203157080000", "203157090000", "203157100000", "203157110000", "203157120000",
    "203157130000",
}
GENERAL_HOSPITAL_CODES = {"203156010100", "203156010200", "203156010300"}
EMERGENCY_CODES = {"203156070000"}
CHILD_WELFARE_CODES = {
    "203160030100", "203160030200", "203160030300", "203160030400",
    "203161091300", "203161092700",
}
WOMEN_WELFARE_CODES = {
    "203160030500", "203161090400", "203161092000", "203161092200", "203161092500",
    "203161094000", "203161095100", "203161095200", "203161095300",
}
ELDERLY_WELFARE_CODES = {
    "203160010100", "203160010200", "203160030600", "203160030800", "203160031000",
    "203161090300", "203161091400", "203161091800", "203161091900", "203161093500",
    "203161093600", "203161093700", "203161093800",
}
DISABLED_WELFARE_CODES = {
    "203160020100", "203160020200", "203160020300", "203160020400", "203160020500",
    "203160020600", "203160020700", "203160020800", "203160020900", "203161050000",
    "203161090100", "203161090200", "203161091200", "203161091500", "203161091600",
}


def source_where_clause() -> str:
    exact_codes = {
        "401001020000", "404004040000", "203089010100", "403002010600", "403003010200",
        "403002010000",
        "403002110000", "403003010500", "403003010800", "403003010100", "403003010300",
        "403003010400", "403003010700", "403003010900", "403002020000", "103001021300",
        "103001021200", "103001021201", "103001021202", "103001021203", "103001021204",
        "103001090300", "103001090400", "103001090500", "103001090600", "103001170500",
        "103001180200", "103001180300", "103001180400", "103001021100", "103001021101",
        "103001021102", "103001021103", "103001021104", "103001021105", "103001021400",
        "203046020000", "203045020000", "203156070000", "203158000000", "406007000000",
        "406008000000", "203091030100", "203094040100",
    }
    exact_codes.update(CARE_CODES | CLINIC_CODES | GENERAL_HOSPITAL_CODES | EMERGENCY_CODES)
    exact_codes.update(CHILD_WELFARE_CODES | WOMEN_WELFARE_CODES | ELDERLY_WELFARE_CODES | DISABLED_WELFARE_CODES)
    codes = ",".join(f"'{code}'" for code in sorted(exact_codes))
    patterns = [
        "poi_cl_dc LIKE '402001%'", "poi_cl_dc LIKE '409001%'", "poi_cl_dc LIKE '409002%'",
        "poi_cl_dc LIKE '20316403%'", "poi_cl_dc LIKE '203156%'", "poi_cl_dc LIKE '203157%'",
    ]
    name_patterns = [
        "poi_nm LIKE '%기숙사%'", "poi_nm LIKE '%백화점%'", "poi_nm LIKE '%보건소%'",
        "poi_nm LIKE '%보건지소%'", "poi_nm LIKE '%보건진료소%'", "poi_nm LIKE '%놀이터%'",
        "poi_nm LIKE '%AK플라자%'", "poi_nm LIKE '%AK프라자%'",
    ]
    return " OR ".join([f"poi_cl_dc IN ({codes})", *patterns, *name_patterns])


def classify_poi(code: str, name: str) -> str | None:
    code = str(code or "").strip()
    name = str(name or "").strip()
    # Apply explicit source classes first. This prevents a bus stop named
    # after a nearby hospital, store, dorm, or playground from changing type.
    if code in {"403002010000", "403002010600"}:
        return "bus_stop"
    if code in {"401001020000", "404004040000"}:
        return "housing"
    if code == "203089010100" and "기숙사" in name and "고시원" not in name:
        return "housing"
    if code == "403003010200":
        return "ktx_station"
    if code in {"403002110000", "403003010500", "403003010800"}:
        return "subway_station"
    if code in {"403003010100", "403003010900"}:
        return "subway_station" if re.search(r"지하철|도시철도|전철|subway|metro", name, re.I) else "railway_station"
    if code in {"403003010300", "403003010400", "403003010700"}:
        return "railway_station"
    if code == "403002020000":
        return "parking"
    if code == "203158000000":
        return "health_center"

    for key, codes in SCHOOL_CODES.items():
        if code in codes:
            return key
    if code in CARE_CODES:
        return "childcare"
    if code == "103001021400":
        return "kindergarten"
    if code == "203046020000":
        return "convenience"
    if code == "203045020000":
        return "large_mart"
    if code in GENERAL_HOSPITAL_CODES:
        return "general_hospital"
    if code in EMERGENCY_CODES:
        return "emergency_medical"
    if code == "203156000000" and any(token in name for token in ("보건소", "보건지소", "보건진료소")):
        return None
    if code in CLINIC_CODES:
        return "clinic"
    if code.startswith("402001"):
        return "park"
    if code in CHILD_WELFARE_CODES:
        return "child_welfare"
    if code in WOMEN_WELFARE_CODES:
        return "women_welfare"
    if code in ELDERLY_WELFARE_CODES:
        return "elderly_welfare"
    if code in DISABLED_WELFARE_CODES:
        return "disabled_welfare"
    if code in {"406007000000", "406008000000"}:
        return "public_library"
    if code.startswith(("409001", "409002", "20316403")):
        return "sports"
    if code == "203091030100":
        return "cafe"
    if code == "203094040100":
        return "cinema"

    # The source class table has no department-store category. Limit this
    # name-based supplement to established department-store names, and skip
    # bus-stop and entrance records.
    department_store_names = (
        "현대백화점", "롯데백화점", "신세계백화점", "갤러리아백화점", "대구백화점",
        "동아백화점", "그랜드백화점", "뉴코아백화점", "세이백화점", "NC백화점",
        "엔씨백화점", "AK플라자", "AK프라자",
    )
    if not code.startswith(("403", "405")) and any(token in name for token in department_store_names):
        return "department_store"

    # No dedicated child-playground class is present. Use names only when the
    # POI class denotes a park/location/building, not a business or transit stop.
    playground_location_codes = {"401001030000", "401001110000", "402003000000", "402006070000"}
    playground_name = "놀이터" in name and any(
        token in name for token in ("어린이", "키즈", "꾸러기", "공원", "창의", "놀이터")
    )
    playground_exclusions = ("애견", "미술", "수학", "학원", "교습", "뽑기", "게임", "코인", "카페", "식당", "게스트하우스")
    if (
        code in playground_location_codes
        and playground_name
        and not any(token in name for token in playground_exclusions)
    ):
        return "playground"

    # A few explicit dormitory POIs use a lodging/building/education class
    # instead of the dormitory class. Do not treat convenience stores, bus
    # stops, or entrances with a dorm name as dormitories.
    dormitory_name_codes = {"401001010000", "401001030000", "401001110000", "203088000000", "103001020000"}
    if code in dormitory_name_codes and "기숙사" in name and "고시원" not in name:
        return "housing"

    if (
        code == "203156000000"
        and "병원" in name
        and not any(token in name for token in ("보건소", "버스정류장", "입구"))
    ):
        return "clinic"
    return None


def park_display_name(properties: dict, park_id: str) -> str:
    return str(properties.get("name") or properties.get("DAN_NM") or park_id)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--poi-root", type=Path, default=DEFAULT_POI_ROOT)
    parser.add_argument("--osm-pbf", type=Path, default=DEFAULT_PBF)
    args = parser.parse_args()
    poi_root = args.poi_root.expanduser().resolve()
    pbf = args.osm_pbf.expanduser().resolve()
    if not poi_root.exists():
        raise FileNotFoundError(f"POI source folder was not found: {poi_root}")
    if not pbf.exists():
        raise FileNotFoundError(f"South Korea road-network PBF was not found: {pbf}")

    shapefiles = sorted(poi_root.rglob("TN_POI_*.shp"))
    if len(shapefiles) != 16:
        raise ValueError(f"Expected 16 regional POI layers, found {len(shapefiles)}")

    source_counts = Counter()
    all_rows: list[dict] = []
    seen_ids: set[str] = set()
    duplicate_count = 0
    selected_unclassified = 0
    latest_observed = None
    earliest_observed = None
    total_source_rows = 0
    where = source_where_clause()

    print(f"Reading candidate POIs from {len(shapefiles)} regional layers", flush=True)
    for position, path in enumerate(shapefiles, start=1):
        info = pyogrio.read_info(path)
        total_source_rows += int(info.get("features") or 0)
        frame = pyogrio.read_dataframe(
            path,
            columns=["nf_id", "poi_nm", "poi_cl_dc", "dacol_dt", "obchg_dt"],
            where=where,
        )
        region = path.parent.parent.name
        print(f"  [{position}/{len(shapefiles)}] {region}: {len(frame):,} candidate rows", flush=True)
        if frame.empty:
            continue

        frame["facility"] = [classify_poi(code, name) for code, name in zip(frame.poi_cl_dc, frame.poi_nm)]
        selected_unclassified += int(frame.facility.isna().sum())
        frame = frame.loc[frame.facility.notna()].copy()
        if frame.empty:
            continue
        frame["nf_id"] = frame.nf_id.astype(str)
        duplicate_mask = frame.nf_id.isin(seen_ids)
        duplicate_count += int(duplicate_mask.sum())
        frame = frame.loc[~duplicate_mask].copy()
        seen_ids.update(frame.nf_id.tolist())
        source_counts.update(frame.facility.tolist())

        dates = []
        for column in ("dacol_dt", "obchg_dt"):
            if column in frame:
                dates.extend(value for value in frame[column].dropna().tolist())
        if dates:
            date_values = [str(value)[:10] for value in dates]
            current_min, current_max = min(date_values), max(date_values)
            earliest_observed = min(earliest_observed or current_min, current_min)
            latest_observed = max(latest_observed or current_max, current_max)

        frame["_region"] = region
        all_rows.append(frame[["nf_id", "poi_nm", "poi_cl_dc", "facility", "_region", "geometry"]])

    if not all_rows:
        raise ValueError("No requested POI categories were classified from the latest source")
    pois = gpd.GeoDataFrame(pd.concat(all_rows, ignore_index=True), geometry="geometry", crs="EPSG:5179")
    pois["geometry"] = pois.geometry.representative_point()
    pois = pois.to_crs("EPSG:4326")
    poi_lon = pois.geometry.x.to_numpy()
    poi_lat = pois.geometry.y.to_numpy()
    poi_facility = pois.facility.to_numpy()

    facility_source_counts = {key: int(source_counts.get(key, 0)) for key in FACILITY_KEYS}
    facility_definitions = []
    for key, category, name, life_sphere in FACILITIES:
        rows = facility_source_counts[key]
        note = "분류체계 코드(poi_cl_dc)로 구분"
        if key == "department_store":
            note = "전용 분류코드가 없어 주요 백화점 체인명이 POI 명칭에 있는 경우만 포함"
        elif key == "playground":
            note = "전용 분류코드가 없어 공원·장소·건물 코드와 놀이터 명칭을 함께 확인"
        elif key == "health_center":
            note = "공중보건의료업 코드(203158000000)로 구분"
        elif key == "housing":
            note = "공동주택 분류코드와 기숙사 명칭을 사용; 고시원은 제외"
        elif key in {"subway_station", "railway_station"}:
            note = "역 분류코드를 사용; 철도·지하철 공용/기타역은 이름에 지하철이 있으면 지하철역으로 구분"
        elif key == "clinic":
            note = "종합병원·응급의료시설을 제외한 병원·의원 분류코드"
        facility_definitions.append(
            {
                "id": key,
                "category": category,
                "name": name,
                "life_sphere": life_sphere,
                "source_rows": rows,
                "source_status": "분류 가능" if rows else "미분류",
                "source_note": note if rows else "지정 자료에서 이 시설 유형을 식별할 분류값 또는 명칭을 찾지 못함",
            }
        )

    with PARK_GEOJSON.open(encoding="utf-8") as stream:
        park_geojson = json.load(stream)
    park_features = park_geojson.get("features", [])
    parks = gpd.GeoDataFrame.from_features(park_features, crs="EPSG:4326")
    if "id" not in parks:
        raise ValueError("Industrial-park GeoJSON is missing feature ids")
    parks["_park_id"] = parks.id.astype(str)
    parks["_park_name"] = [park_display_name(feature["properties"], str(feature["properties"].get("id", ""))) for feature in park_features]
    park_points = parks.geometry.representative_point()
    parks["_lon"] = park_points.x.to_numpy()
    parks["_lat"] = park_points.y.to_numpy()
    parks["_grid_lon"] = np.floor(parks["_lon"] / 0.5).astype(int)
    parks["_grid_lat"] = np.floor(parks["_lat"] / 0.5).astype(int)
    counts_by_park: dict[str, dict[str, int]] = {}
    park_names: dict[str, str] = {}
    groups = list(parks.groupby(["_grid_lon", "_grid_lat"], sort=False))
    print(
        f"Routing {int(pois.facility.notna().sum()):,} classified POIs to {len(parks):,} parks "
        f"in {len(groups)} road windows (estimated driving time <= 20 minutes)",
        flush=True,
    )

    completed = 0
    for window_number, ((grid_lon, grid_lat), park_group) in enumerate(groups, start=1):
        minx, maxx = grid_lon * 0.5 - 0.4, (grid_lon + 1) * 0.5 + 0.4
        miny, maxy = grid_lat * 0.5 - 0.3, (grid_lat + 1) * 0.5 + 0.3
        local_mask = (
            (poi_lon >= minx) & (poi_lon <= maxx) & (poi_lat >= miny) & (poi_lat <= maxy)
        )
        local_positions = np.flatnonzero(local_mask)
        if not len(local_positions):
            for _, park in park_group.iterrows():
                park_id = str(park["_park_id"])
                counts_by_park[park_id] = {key: 0 for key in FACILITY_KEYS}
                park_names[park_id] = str(park["_park_name"])
            completed += len(park_group)
            continue

        print(
            f"  Road window {window_number}/{len(groups)}: parks {completed + 1:,}-"
            f"{completed + len(park_group):,}; local POIs {len(local_positions):,}",
            flush=True,
        )
        osm = OSM(
            str(pbf), bounding_box=[minx, miny, maxx, maxy], keep_node_info=False,
            workers=2, progress=False,
        )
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
                park_id = str(park["_park_id"])
                counts_by_park[park_id] = {key: 0 for key in FACILITY_KEYS}
                park_names[park_id] = str(park["_park_name"])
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
        local_pois = pois.iloc[local_positions]
        poi_projected = local_pois.to_crs("EPSG:5186")
        poi_xy = np.column_stack([poi_projected.geometry.x, poi_projected.geometry.y])
        poi_connector, poi_node_indexes = node_tree.query(poi_xy, workers=-1)
        poi_nodes = np.asarray(node_ids, dtype=object)[poi_node_indexes]
        poi_types = local_pois.facility.to_numpy()

        # Store sorted point-to-road connector lengths at each node/category.
        # This avoids rescanning every POI for every park during Dijkstra.
        offsets_by_node: dict[object, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
        for offset, node, facility in zip(poi_connector, poi_nodes, poi_types):
            offsets_by_node[node][FACILITY_INDEX[str(facility)]].append(connector_seconds(offset))
        offsets_by_node = {
            node: {category: np.sort(values) for category, values in per_category.items()}
            for node, per_category in offsets_by_node.items()
        }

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
                remaining = TIME_LIMIT_SECONDS - connector_seconds(park_connector[i]) - float(network_distance)
                if remaining < 0:
                    continue
                categories = offsets_by_node.get(node)
                if not categories:
                    continue
                for category_index, offsets in categories.items():
                    facility_counts[FACILITY_KEYS[category_index]] += int(np.searchsorted(offsets, remaining, side="right"))
            park_id = str(park["_park_id"])
            counts_by_park[park_id] = facility_counts
            park_names[park_id] = str(park["_park_name"])

        completed += len(park_group)
        print(f"  Counted {completed:,}/{len(parks):,} parks", flush=True)
        del graph, node_points, node_projected, node_tree, poi_projected, poi_xy, poi_connector, poi_nodes, poi_types, offsets_by_node
        del park_xy, park_connector, start_nodes
        gc.collect()

    result = {
        "source": {
            "year": "latest",
            "poi_root": "zoning/indcluster data/POI (사용자 지정 원본 폴더)",
            "poi_files": [str(path.relative_to(poi_root)) for path in shapefiles],
            "poi_file_count": len(shapefiles),
            "poi_rows": int(sum(facility_source_counts.values())),
            "poi_rows_before_deduplication": int(sum(facility_source_counts.values()) + duplicate_count),
            "poi_source_rows_total": int(total_source_rows),
            "poi_fields_used": ["poi_cl_dc", "poi_nm", "geometry", "nf_id", "dacol_dt", "obchg_dt"],
            "poi_classification_workbook": "TN_ASORTCL_v.1.4.xlsx (2026-01-22)",
            "poi_selected_date_min": earliest_observed,
            "poi_selected_date_max": latest_observed,
            "selected_candidate_rows_unclassified": int(selected_unclassified),
            "duplicate_nf_id_rows_removed": int(duplicate_count),
            "travel_time_limit_seconds": TIME_LIMIT_SECONDS,
            "distance_method": "대표점·POI 도로 연결구간은 30km/h, OSM maxspeed 우선 및 도로등급별 기본속도로 추정한 차량 주행시간 합계가 20분 이내인 POI 집계",
            "road_network": "Geofabrik South Korea latest OSM driving network; estimated travel time, no live traffic",
            "life_sphere_rule": "생활권은 분류 메타데이터로 표시하며 수치 기준은 차량 네트워크 추정시간 20분",
        },
        "facilities": facility_definitions,
        "classified_source_rows": facility_source_counts,
        "parks": {
            park_id: {"name": park_names[park_id], "counts": counts_by_park[park_id]}
            for park_id in counts_by_park
        },
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote latest POI count matrix for {len(counts_by_park):,} parks to {OUTPUT}", flush=True)


if __name__ == "__main__":
    main()
