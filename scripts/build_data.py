"""Convert the OSM POI shapefile to a small browser-friendly coordinate file."""
import json
from pathlib import Path

import geopandas as gpd

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "poi-osm" / "gis_osm_pois_free_1.shp"
BOUNDARIES = ROOT / "data" / "boundaries" / "skorea-provinces-2018-geo.json"
OUTPUT = ROOT / "dist" / "data"
OUTPUT.mkdir(parents=True, exist_ok=True)

pois = gpd.read_file(SOURCE)
if pois.crs is None:
    raise ValueError("POI shapefile has no coordinate reference system")
pois = pois.to_crs("EPSG:4326")
coords = [[round(float(p.x), 6), round(float(p.y), 6)] for p in pois.geometry if p is not None and not p.is_empty]
(OUTPUT / "poi-points.json").write_text(json.dumps(coords, separators=(",", ":")), encoding="utf-8")
boundaries = gpd.read_file(BOUNDARIES).to_crs("EPSG:4326")
boundaries["geometry"] = boundaries.geometry.simplify(0.001, preserve_topology=True)
(OUTPUT / "provinces.geo.json").write_text(boundaries.to_json(drop_id=True), encoding="utf-8")
print(f"Wrote {len(coords):,} POI coordinates")
