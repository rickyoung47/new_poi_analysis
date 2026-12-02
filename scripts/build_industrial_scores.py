"""Build industrial-park polygons and OSM driving-network POI counts."""
from __future__ import annotations

import argparse
import gc
import json
import re
import tempfile
import urllib.request
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
from pyrosm import OSM
from scipy.spatial import cKDTree
from shapely.geometry import Point
from build_park_geojson import write_park_geojson
from build_pca import main as build_pca_results

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist" / "data"
PBF_URL = "https://download.geofabrik.de/asia/south-korea-latest.osm.pbf"
FACILITIES = [
    ("education", "교육", "초·중·고등학교", {"school"}),
    ("university", "교육", "대학교", {"university", "college"}),
    ("childcare", "보육", "어린이집", set()),
    ("kindergarten", "보육", "유치원", {"kindergarten"}),
    ("convenience", "상업", "편의점", {"convenience"}),
    ("supermarket", "상업", "대형마트", {"supermarket", "department_store", "mall"}),
    ("market", "상업", "시장", {"marketplace"}),
    ("restaurant", "상업", "음식점", {"restaurant", "fast_food"}),
    ("clinic", "의료", "병·의원", {"hospital", "dentist"}),
    ("emergency", "의료", "응급의료시설", set()),
    ("general_hospital", "의료", "종합병원", set()),
    ("welfare", "복지", "어린이·여성·노인·장애인 복지시설", set()),
    ("library", "문화·체육", "도서관", {"library"}),
    ("sports", "문화·체육", "체육시설", {"sports_centre", "pitch", "swimming_pool", "stadium", "golf_course"}),
    ("cafe", "문화·체육", "카페", {"cafe"}),
    ("cinema", "문화·체육", "영화관", {"cinema"}),
    ("performance", "문화·체육", "공연·전시시설", {"theatre", "arts_centre", "museum"}),
    ("youth", "문화·체육", "청소년수련시설", set()),
]
FACILITY_KEYS = [f[0] for f in FACILITIES]

def match_facility(row):
    cls = str(row.get("fclass", ""))
    name = str(row.get("name", ""))
    # Only disambiguate overlapping OSM classes with explicit name evidence.
    if cls == "kindergarten":
        return "childcare" if re.search(r"어린이집|보육원|daycare|childcare", name, re.I) else "kindergarten"
    if cls == "hospital":
        if re.search(r"응급의료|응급센터|emergency", name, re.I):
            return "emergency"
        if re.search(r"종합병원|대학병원|의료원", name):
            return "general_hospital"
        return "clinic"
    if cls == "dentist":
        return "clinic"
    if cls == "community_centre" and re.search(r"청소년|수련관|청소년문화", name):
        return "youth"
    if cls == "community_centre" and re.search(r"복지|사회복지|노인|장애인|여성|아동", name):
        return "welfare"
    if cls == "public_building" and re.search(r"복지|사회복지|노인|장애인|여성|아동", name):
        return "welfare"
    for key, _, _, classes in FACILITIES:
        if cls in classes:
            return key
    return None

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--osm-pbf", type=Path, default=Path(tempfile.gettempdir()) / "south-korea-latest.osm.pbf")
    args = parser.parse_args()
    pbf = args.osm_pbf
    if not pbf.exists():
        pbf.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading current OSM road network to {pbf}", flush=True)
        urllib.request.urlretrieve(PBF_URL, pbf)

    parks = gpd.read_file(ROOT / "data" / "DAM_DAN" / "DAM_DAN.shp", encoding="cp949")
    parks["geometry"] = parks.geometry.make_valid()
    parks["geometry"] = parks.geometry.simplify(60, preserve_topology=True)
    parks = parks.to_crs("EPSG:4326")
    pois = gpd.read_file(ROOT / "data" / "poi-osm" / "gis_osm_pois_free_1.shp")
    if pois.crs is None:
        raise ValueError("POI layer has no CRS")
    pois = pois.to_crs("EPSG:4326")
    pois["facility"] = pois.apply(match_facility, axis=1)
    pois = pois[pois.facility.notna() & pois.geometry.notna()].copy()

    scores = {}
    park_points = gpd.GeoSeries(parks.geometry.representative_point(), crs="EPSG:4326")
    parks = parks.assign(_lon=park_points.x.to_numpy(), _lat=park_points.y.to_numpy())
    # Small overlapping windows keep peak memory bounded while retaining all roads
    # a <=20 km route could use. The windows are deliberately wider than 20 km.
    parks["_grid_lon"] = np.floor(parks._lon / 0.5).astype(int)
    parks["_grid_lat"] = np.floor(parks._lat / 0.5).astype(int)
    groups = list(parks.groupby(["_grid_lon", "_grid_lat"], sort=False))
    print(f"Routing {len(parks):,} industrial parks across {len(groups):,} local road windows", flush=True)
    completed = 0
    for (grid_lon, grid_lat), park_group in groups:
        minx, maxx = grid_lon * .5 - .4, (grid_lon + 1) * .5 + .4
        miny, maxy = grid_lat * .5 - .3, (grid_lat + 1) * .5 + .3
        poi_mask = pois.geometry.x.between(minx, maxx) & pois.geometry.y.between(miny, maxy)
        local_pois = pois.loc[poi_mask]
        if local_pois.empty:
            for _, park in park_group.iterrows():
                pid = str(park["DAN_ID"])
                counts = {key: 0 for key in FACILITY_KEYS}
                scores[pid] = {"counts": counts, "score": 0}
            completed += len(park_group)
            continue

        print(f"Loading road window {completed + 1:,}/{len(parks):,} parks", flush=True)
        osm = OSM(str(pbf), bounding_box=[minx, miny, maxx, maxy], keep_node_info=False, workers=2, progress=False)
        nodes, edges = osm.get_network(network_type="driving", nodes=True, tags_to_keep=["highway", "oneway", "access", "maxspeed"])
        if len(nodes) == 0 or len(edges) == 0:
            graph = None
        else:
            graph = OSM.to_graph(nodes, edges, graph_type="networkx", network_type="driving", simplify=True, retain_all=True)
        del nodes, edges, osm
        gc.collect()
        if graph is None or graph.number_of_nodes() == 0:
            for _, park in park_group.iterrows():
                pid = str(park["DAN_ID"])
                counts = {key: 0 for key in FACILITY_KEYS}
                scores[pid] = {"counts": counts, "score": 0}
            completed += len(park_group)
            continue

        node_ids = list(graph.nodes)
        node_points = gpd.GeoDataFrame({"node": node_ids}, geometry=[Point(graph.nodes[n].get("x", graph.nodes[n].get("lon")), graph.nodes[n].get("y", graph.nodes[n].get("lat"))) for n in node_ids], crs="EPSG:4326")
        node_projected = node_points.to_crs("EPSG:5186")
        node_tree = cKDTree(np.column_stack([node_projected.geometry.x, node_projected.geometry.y]))

        poi_projected = local_pois.to_crs("EPSG:5186")
        poi_xy = np.column_stack([poi_projected.geometry.x, poi_projected.geometry.y])
        poi_snap, poi_indices = node_tree.query(poi_xy, workers=-1)
        poi_nodes = np.asarray(node_ids, dtype=object)[poi_indices]
        poi_facilities = local_pois.facility.to_numpy()
        poi_indexes_by_node = {}
        for poi_index, node in enumerate(poi_nodes):
            poi_indexes_by_node.setdefault(node, []).append(poi_index)

        local_park_points = gpd.GeoSeries(park_group.geometry.representative_point(), crs="EPSG:4326").to_crs("EPSG:5186")
        park_xy = np.column_stack([local_park_points.x, local_park_points.y])
        park_snap, park_indices = node_tree.query(park_xy, workers=-1)
        start_nodes = np.asarray(node_ids, dtype=object)[park_indices]
        for i, (_, park) in enumerate(park_group.iterrows()):
            reachable = nx.single_source_dijkstra_path_length(graph, start_nodes[i], cutoff=max(0, 20_000 - float(park_snap[i])), weight="length")
            counts = {key: 0 for key in FACILITY_KEYS}
            for node, distance in reachable.items():
                for poi_index in poi_indexes_by_node.get(node, []):
                    if float(park_snap[i]) + distance + float(poi_snap[poi_index]) <= 20_000:
                        counts[poi_facilities[poi_index]] += 1
            pid = str(park["DAN_ID"])
            scores[pid] = {"counts": counts, "score": sum(counts.values())}
        completed += len(park_group)
        print(f"Scored {completed:,}/{len(parks):,} parks", flush=True)
        del graph, node_points, node_projected, node_tree, poi_projected, poi_xy, poi_snap, poi_nodes, poi_facilities, poi_indexes_by_node, park_xy, park_snap, start_nodes
        gc.collect()

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "facility-scores.json").write_text(json.dumps({"facilities": [{"id": k, "category": c, "name": n} for k,c,n,_ in FACILITIES], "parks": scores, "distance_m": 20000, "network": "OSM driving"}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    write_park_geojson()
    build_pca_results()
    stale_points = OUT / "poi-points.json"
    if stale_points.exists():
        stale_points.unlink()
    print(f"Wrote network scores for {len(parks):,} industrial parks", flush=True)

if __name__ == "__main__":
    main()
