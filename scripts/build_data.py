"""Build a simplified province boundary file for the browser map."""
from pathlib import Path

import geopandas as gpd

ROOT = Path(__file__).resolve().parents[1]
BOUNDARIES = ROOT / "data" / "boundaries" / "skorea-provinces-2018-geo.json"
OUTPUT = ROOT / "dist" / "data"
OUTPUT.mkdir(parents=True, exist_ok=True)

boundaries = gpd.read_file(BOUNDARIES).to_crs("EPSG:4326")
boundaries["geometry"] = boundaries.geometry.simplify(0.001, preserve_topology=True)
(OUTPUT / "provinces.geo.json").write_text(boundaries.to_json(drop_id=True), encoding="utf-8")
stale_points = OUTPUT / "poi-points.json"
if stale_points.exists():
    stale_points.unlink()
print(f"Wrote {len(boundaries):,} province boundaries")
