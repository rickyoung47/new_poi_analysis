"""Build 2015 and latest POI counts from sampled industrial-park boundaries."""
from __future__ import annotations

import gc
import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import pyogrio
from pyrosm import OSM
from scipy.spatial import cKDTree
from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_pca_counts as old_source  # noqa: E402
import build_pca2_counts as latest_source  # noqa: E402
from driving_time import TIME_LIMIT_SECONDS, assign_travel_times, connector_seconds  # noqa: E402

PARK_PATH = ROOT / "data" / "DAM_DAN" / "DAM_DAN.shp"
OLD_OUTPUT = ROOT / "dist" / "data" / "pca-boundary-facility-counts.json"
LATEST_OUTPUT = ROOT / "dist" / "data" / "pca2-boundary-facility-counts.json"
DISTANCE_M = 20_000
BOUNDARY_SAMPLE_M = 100
FACILITIES = old_source.FACILITIES
FACILITY_KEYS = [item[0] for item in FACILITIES]
FACILITY_INDEX = {key: index for index, key in enumerate(FACILITY_KEYS)}


def _load_2015() -> tuple[gpd.GeoDataFrame, dict]:
    pois = pyogrio.read_dataframe(old_source.POI_PATH, columns=["fclass", "name"])
    pois["facility"] = pois.apply(old_source.classify_poi, axis=1)
    classified = pois.loc[pois.facility.notna()].copy()
    counts = Counter(classified.facility.tolist())
    classified = classified[["facility", "geometry"]].reset_index(drop=True).to_crs("EPSG:4326")
    metadata = json.loads((ROOT / "dist" / "data" / "pca-facility-counts.json").read_text(encoding="utf-8"))
    return classified, {
        "year": 2015,
        "poi_file": "data/poi-osm/gis_osm_pois_free_1.shp",
        "poi_rows": int(len(classified)),
        "poi_fields_used": ["fclass", "name", "geometry"],
        "facility_source_rows": {key: int(counts.get(key, 0)) for key in FACILITY_KEYS},
        "facilities": metadata["facilities"],
    }


def _load_latest(poi_root: Path) -> tuple[gpd.GeoDataFrame, dict]:
    files = sorted(poi_root.rglob("TN_POI_*.shp"))
    if len(files) != 16:
        raise ValueError(f"Expected 16 regional POI layers, found {len(files)} under {poi_root}")
    frames = []
    source_counts: Counter = Counter()
    duplicate_ids: set[str] = set()
    duplicate_count = 0
    selected_unclassified = 0
    latest_date = None
    earliest_date = None
    where = latest_source.source_where_clause()
    prior_metadata = json.loads((ROOT / "dist" / "data" / "pca2-facility-counts.json").read_text(encoding="utf-8"))
    print(f"Reading latest POI candidates from {len(files)} regional layers", flush=True)
    for number, path in enumerate(files, start=1):
        frame = pyogrio.read_dataframe(
            path,
            columns=["nf_id", "poi_nm", "poi_cl_dc", "dacol_dt", "obchg_dt"],
            where=where,
        )
        print(f"  [{number}/{len(files)}] {path.parent.parent.name}: {len(frame):,} candidates", flush=True)
        if frame.empty:
            continue
        frame["facility"] = [
            latest_source.classify_poi(code, name)
            for code, name in zip(frame.poi_cl_dc, frame.poi_nm)
        ]
        selected_unclassified += int(frame.facility.isna().sum())
        frame = frame.loc[frame.facility.notna()].copy()
        if frame.empty:
            continue
        frame["nf_id"] = frame.nf_id.astype(str)
        duplicate_mask = frame.nf_id.isin(duplicate_ids)
        duplicate_count += int(duplicate_mask.sum())
        frame = frame.loc[~duplicate_mask].copy()
        duplicate_ids.update(frame.nf_id.tolist())
        source_counts.update(frame.facility.tolist())
        date_values = []
        for column in ("dacol_dt", "obchg_dt"):
            if column in frame:
                date_values.extend(str(value)[:10] for value in frame[column].dropna().tolist())
        if date_values:
            low, high = min(date_values), max(date_values)
            earliest_date = min(earliest_date or low, low)
            latest_date = max(latest_date or high, high)
        frames.append(frame[["facility", "geometry"]])
    if not frames:
        raise ValueError("No requested latest POI facilities were found")
    pois = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs="EPSG:5179")
    pois["geometry"] = pois.geometry.representative_point()
    pois = pois.to_crs("EPSG:4326")
    facilities = prior_metadata["facilities"]
    return pois, {
        "year": "latest",
        "poi_root": "zoning/indcluster data/POI",
        "poi_files": [str(path.relative_to(poi_root)) for path in files],
        "poi_file_count": len(files),
        "poi_rows": int(len(pois)),
        "poi_fields_used": ["poi_cl_dc", "poi_nm", "geometry", "nf_id", "dacol_dt", "obchg_dt"],
        "poi_classification_workbook": "TN_ASORTCL_v.1.4.xlsx (2026-01-22)",
        "poi_selected_date_min": earliest_date,
        "poi_selected_date_max": latest_date,
        "selected_candidate_rows_unclassified": int(selected_unclassified),
        "duplicate_nf_id_rows_removed": int(duplicate_count),
        "facility_source_rows": {key: int(source_counts.get(key, 0)) for key in FACILITY_KEYS},
        "facilities": facilities,
    }


def _line_parts(geometry):
    if geometry is None or geometry.is_empty:
        return []
    if isinstance(geometry, LineString):
        return [geometry]
    if hasattr(geometry, "geoms"):
        output = []
        for part in geometry.geoms:
            output.extend(_line_parts(part))
        return output
    return []


def _sample_boundary_points(parks: gpd.GeoDataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    projected = parks.to_crs("EPSG:5186")
    points: list[Point] = []
    park_indexes: list[int] = []
    for park_index, geometry in enumerate(projected.geometry):
        lines = _line_parts(geometry.boundary)
        for line in lines:
            length = float(line.length)
            if length <= 0:
                continue
            distances = np.arange(0, length, BOUNDARY_SAMPLE_M, dtype=float).tolist()
            if not distances or length - distances[-1] > 1e-6:
                distances.append(length)
            for distance in distances:
                points.append(line.interpolate(float(distance)))
                park_indexes.append(park_index)
    samples = gpd.GeoSeries(points, crs="EPSG:5186").to_crs("EPSG:4326")
    return (
        samples.x.to_numpy(),
        samples.y.to_numpy(),
        np.asarray(park_indexes, dtype=np.int32),
    )


def _index_pois(local: gpd.GeoDataFrame, node_tree: cKDTree, node_ids: list, node_array: np.ndarray):
    if local.empty:
        return {}, {
            "positions": np.empty(0, dtype=np.int64),
            "nodes": np.empty(0, dtype=object),
            "facility_indexes": np.empty(0, dtype=np.int16),
            "offsets": np.empty(0, dtype=float),
        }
    projected = local.to_crs("EPSG:5186")
    xy = np.column_stack([projected.geometry.x, projected.geometry.y])
    connector, indexes = node_tree.query(xy, workers=-1)
    nodes = node_array[indexes]
    facility_indexes = np.asarray([FACILITY_INDEX[str(value)] for value in local.facility], dtype=np.int16)
    by_node: dict[object, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    for offset, node, facility_index in zip(connector, nodes, facility_indexes):
        by_node[node][int(facility_index)].append(connector_seconds(offset))
    return (
        {
            node: {facility_index: np.sort(offsets) for facility_index, offsets in categories.items()}
            for node, categories in by_node.items()
        },
        {
            "positions": local.index.to_numpy(dtype=np.int64),
            "nodes": nodes,
            "facility_indexes": facility_indexes,
            "offsets": np.asarray([connector_seconds(value) for value in connector], dtype=float),
        },
    )


def _internal_positions_by_park(
    park_group: gpd.GeoDataFrame,
    pois: gpd.GeoDataFrame,
    poi_lon: np.ndarray,
    poi_lat: np.ndarray,
) -> dict[int, np.ndarray]:
    bounds = park_group.geometry.bounds
    candidates = np.flatnonzero(
        (poi_lon >= float(bounds.minx.min()))
        & (poi_lon <= float(bounds.maxx.max()))
        & (poi_lat >= float(bounds.miny.min()))
        & (poi_lat <= float(bounds.maxy.max()))
    )
    if not len(candidates):
        return {int(index): np.empty(0, dtype=np.int64) for index in park_group.index}

    tree = STRtree(pois.geometry.iloc[candidates].array)
    return {
        int(index): candidates[tree.query(park.geometry, predicate="covers")]
        for index, park in park_group.iterrows()
    }


def _subset_indexed_pois(records: dict, local_positions: np.ndarray, selected_positions: np.ndarray) -> dict:
    if not len(selected_positions) or not len(local_positions):
        return {}
    rows = np.searchsorted(local_positions, selected_positions)
    within = rows < len(local_positions)
    rows = rows[within]
    requested = selected_positions[within]
    rows = rows[local_positions[rows] == requested]
    by_node: dict[object, dict[int, list[float]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        by_node[records["nodes"][row]][int(records["facility_indexes"][row])].append(float(records["offsets"][row]))
    return {
        node: {facility_index: np.sort(offsets) for facility_index, offsets in categories.items()}
        for node, categories in by_node.items()
    }


def _subtract_counts(total: dict[str, int], excluded: dict[str, int]) -> dict[str, int]:
    return {key: total[key] - excluded.get(key, 0) for key in FACILITY_KEYS}


def _count_reachable(reachable: dict, indexed_pois: dict) -> dict[str, int]:
    counts = {key: 0 for key in FACILITY_KEYS}
    for node, network_distance in reachable.items():
        remaining = TIME_LIMIT_SECONDS - float(network_distance)
        if remaining < 0:
            continue
        categories = indexed_pois.get(node)
        if not categories:
            continue
        for category_index, offsets in categories.items():
            counts[FACILITY_KEYS[category_index]] += int(np.searchsorted(offsets, remaining, side="right"))
    return counts


def _route_and_count(
    parks: gpd.GeoDataFrame,
    boundary_lon: np.ndarray,
    boundary_lat: np.ndarray,
    boundary_park_indexes: np.ndarray,
    old_pois: gpd.GeoDataFrame,
    latest_pois: gpd.GeoDataFrame,
    pbf: Path,
) -> tuple[dict, dict, dict, dict]:
    park_points = parks.geometry.representative_point()
    parks = parks.copy()
    parks["_lon"] = park_points.x.to_numpy()
    parks["_lat"] = park_points.y.to_numpy()
    parks["_grid_lon"] = np.floor(parks["_lon"] / 0.5).astype(int)
    parks["_grid_lat"] = np.floor(parks["_lat"] / 0.5).astype(int)
    old_lon, old_lat = old_pois.geometry.x.to_numpy(), old_pois.geometry.y.to_numpy()
    latest_lon, latest_lat = latest_pois.geometry.x.to_numpy(), latest_pois.geometry.y.to_numpy()
    old_types, latest_types = old_pois.facility.to_numpy(), latest_pois.facility.to_numpy()
    old_counts: dict[str, dict[str, int]] = {}
    latest_counts: dict[str, dict[str, int]] = {}
    old_internal_counts: dict[str, int] = {}
    latest_internal_counts: dict[str, int] = {}
    groups = list(parks.groupby(["_grid_lon", "_grid_lat"], sort=False))
    print(
        f"Routing boundary samples every {BOUNDARY_SAMPLE_M} m for {len(parks):,} parks "
        f"({len(boundary_park_indexes):,} samples, {len(groups)} road windows)",
        flush=True,
    )
    completed = 0
    for window_number, ((grid_lon, grid_lat), park_group) in enumerate(groups, start=1):
        minx, maxx = grid_lon * 0.5 - 0.4, (grid_lon + 1) * 0.5 + 0.4
        miny, maxy = grid_lat * 0.5 - 0.3, (grid_lat + 1) * 0.5 + 0.3
        old_positions = np.flatnonzero((old_lon >= minx) & (old_lon <= maxx) & (old_lat >= miny) & (old_lat <= maxy))
        latest_positions = np.flatnonzero((latest_lon >= minx) & (latest_lon <= maxx) & (latest_lat >= miny) & (latest_lat <= maxy))
        group_indexes = park_group.index.to_numpy(dtype=np.int32)
        old_internal_by_park = _internal_positions_by_park(park_group, old_pois, old_lon, old_lat)
        latest_internal_by_park = _internal_positions_by_park(park_group, latest_pois, latest_lon, latest_lat)
        for park_index, park in park_group.iterrows():
            park_id = str(park["DAN_ID"])
            old_internal_counts[park_id] = int(len(old_internal_by_park[int(park_index)]))
            latest_internal_counts[park_id] = int(len(latest_internal_by_park[int(park_index)]))
        local_sample_mask = np.isin(boundary_park_indexes, group_indexes)
        sample_positions = np.flatnonzero(
            local_sample_mask
            & (boundary_lon >= minx) & (boundary_lon <= maxx)
            & (boundary_lat >= miny) & (boundary_lat <= maxy)
        )
        if not len(sample_positions):
            raise ValueError(f"No boundary samples fell inside road window {window_number}")

        print(
            f"  Road window {window_number}/{len(groups)}: parks {completed + 1:,}-"
            f"{completed + len(park_group):,}; POI 2015/latest {len(old_positions):,}/{len(latest_positions):,}",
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
                park_id = str(park["DAN_ID"])
                zeros = {key: 0 for key in FACILITY_KEYS}
                old_counts[park_id] = zeros.copy()
                latest_counts[park_id] = zeros.copy()
            completed += len(park_group)
            continue

        node_ids = list(graph.nodes)
        node_array = np.asarray(node_ids, dtype=object)
        node_points = gpd.GeoDataFrame(
            {"node": node_ids},
            geometry=[Point(graph.nodes[node].get("x", graph.nodes[node].get("lon")), graph.nodes[node].get("y", graph.nodes[node].get("lat"))) for node in node_ids],
            crs="EPSG:4326",
        )
        node_projected = node_points.to_crs("EPSG:5186")
        node_tree = cKDTree(np.column_stack([node_projected.geometry.x, node_projected.geometry.y]))
        old_local = old_pois.iloc[old_positions]
        latest_local = latest_pois.iloc[latest_positions]
        old_index, old_records = _index_pois(old_local, node_tree, node_ids, node_array)
        latest_index, latest_records = _index_pois(latest_local, node_tree, node_ids, node_array)

        sample_geo = gpd.GeoSeries(
            gpd.points_from_xy(boundary_lon[sample_positions], boundary_lat[sample_positions]), crs="EPSG:4326"
        ).to_crs("EPSG:5186")
        sample_xy = np.column_stack([sample_geo.x, sample_geo.y])
        boundary_connector, boundary_node_indexes = node_tree.query(sample_xy, workers=-1)
        boundary_nodes = node_array[boundary_node_indexes]
        seeds_by_park: dict[int, dict[object, float]] = defaultdict(dict)
        sample_parks = boundary_park_indexes[sample_positions]
        for park_index, node, connector in zip(sample_parks, boundary_nodes, boundary_connector):
            seed_map = seeds_by_park[int(park_index)]
            seed_map[node] = min(seed_map.get(node, float("inf")), connector_seconds(connector))

        for park_index, park in park_group.iterrows():
            seeds = seeds_by_park.get(int(park_index), {})
            reachable = {}
            if seeds:
                source_node = ("__park_boundary_source__", str(park["DAN_ID"]))
                graph.add_node(source_node)
                for node, connector in seeds.items():
                    if connector <= TIME_LIMIT_SECONDS:
                        graph.add_edge(source_node, node, travel_time=float(connector))
                if graph.degree(source_node):
                    reachable = nx.single_source_dijkstra_path_length(
                        graph, source_node, cutoff=TIME_LIMIT_SECONDS, weight="travel_time"
                    )
                    reachable.pop(source_node, None)
                graph.remove_node(source_node)
            park_id = str(park["DAN_ID"])
            old_inside_index = _subset_indexed_pois(
                old_records, old_positions, old_internal_by_park[int(park_index)]
            )
            latest_inside_index = _subset_indexed_pois(
                latest_records, latest_positions, latest_internal_by_park[int(park_index)]
            )
            old_counts[park_id] = _subtract_counts(
                _count_reachable(reachable, old_index), _count_reachable(reachable, old_inside_index)
            )
            latest_counts[park_id] = _subtract_counts(
                _count_reachable(reachable, latest_index), _count_reachable(reachable, latest_inside_index)
            )

        completed += len(park_group)
        print(f"  Counted {completed:,}/{len(parks):,} parks", flush=True)
        del graph, node_points, node_projected, node_tree, old_index, latest_index, seeds_by_park
        del sample_geo, sample_xy, boundary_nodes, boundary_connector, boundary_node_indexes
        gc.collect()
    return old_counts, latest_counts, old_internal_counts, latest_internal_counts


def _write_counts(
    output: Path, source: dict, parks: gpd.GeoDataFrame, counts_by_park: dict, internal_counts_by_park: dict
) -> None:
    facilities = source["facilities"]
    result = {
        "source": {
            "year": source["year"],
            "poi_file": source.get("poi_file"),
            "poi_root": source.get("poi_root"),
            "poi_file_count": source.get("poi_file_count"),
            "poi_files": source.get("poi_files"),
            "poi_rows": source["poi_rows"],
            "poi_fields_used": source["poi_fields_used"],
            "poi_classification_workbook": source.get("poi_classification_workbook"),
            "poi_selected_date_min": source.get("poi_selected_date_min"),
            "poi_selected_date_max": source.get("poi_selected_date_max"),
            "travel_time_limit_seconds": TIME_LIMIT_SECONDS,
            "distance_method": (
                f"산업단지 전체 경계선을 {BOUNDARY_SAMPLE_M}m 간격으로 표본화; 각 표본점과 POI의 도로 연결구간은 30km/h, "
                "도로망은 OSM maxspeed 우선 및 도로등급별 기본속도로 추정한 주행시간을 합산해 20분 이내인 POI를 집계; "
                "산업단지 경계 내부 POI는 해당 단지의 점수 집계에서 제외하고 내부 개수로 별도 기록"
            ),
            "boundary_sample_spacing_m": BOUNDARY_SAMPLE_M,
            "road_network": source.get(
                "road_network", "Geofabrik South Korea latest OSM driving network; estimated travel time, no live traffic"
            ),
            "park_selection": "all parks; national parks are DANJI_TYPE=1",
            "facility_source_rows": source["facility_source_rows"],
        },
        "facilities": facilities,
        "classified_source_rows": source["facility_source_rows"],
        "parks": {
            str(row.DAN_ID): {
                "name": str(row.DAN_NAME),
                "type": str(row.DANJI_TYPE),
                "counts": counts_by_park[str(row.DAN_ID)],
                "internal_facility_count": int(internal_counts_by_park[str(row.DAN_ID)]),
            }
            for row in parks.itertuples()
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote boundary count matrix to {output}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--poi-root", type=Path, default=latest_source.DEFAULT_POI_ROOT)
    parser.add_argument("--osm-pbf", type=Path, default=latest_source.DEFAULT_PBF)
    args = parser.parse_args()
    poi_root = args.poi_root.expanduser().resolve()
    pbf = args.osm_pbf.expanduser().resolve()
    if not pbf.exists():
        raise FileNotFoundError(f"South Korea road-network PBF was not found: {pbf}")

    print("Loading 2015 POI data", flush=True)
    old_pois, old_source_metadata = _load_2015()
    print(f"  Classified {len(old_pois):,} 2015 POIs", flush=True)
    latest_pois, latest_source_metadata = _load_latest(poi_root)
    print(f"  Classified {len(latest_pois):,} latest POIs", flush=True)

    parks = gpd.read_file(PARK_PATH, columns=["DAN_ID", "DAN_NAME", "DANJI_TYPE"]).to_crs("EPSG:4326")
    parks["DAN_ID"] = parks.DAN_ID.astype(str)
    boundary_lon, boundary_lat, boundary_park_indexes = _sample_boundary_points(parks)
    old_counts, latest_counts, old_internal_counts, latest_internal_counts = _route_and_count(
        parks, boundary_lon, boundary_lat, boundary_park_indexes, old_pois, latest_pois, pbf
    )
    _write_counts(OLD_OUTPUT, old_source_metadata, parks, old_counts, old_internal_counts)
    _write_counts(LATEST_OUTPUT, latest_source_metadata, parks, latest_counts, latest_internal_counts)


if __name__ == "__main__":
    main()
