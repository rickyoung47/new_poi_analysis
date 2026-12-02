"""Write simplified industrial-park polygons in WGS84 with computed scores."""
import json
from pathlib import Path

import geopandas as gpd
from shapely.geometry import mapping

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data" / "DAM_DAN" / "DAM_DAN.shp"
SCORES = ROOT / "dist" / "data" / "facility-scores.json"
OUTPUT = ROOT / "dist" / "data" / "industrial-parks.geo.json"

def write_park_geojson(scores_path=SCORES, output_path=OUTPUT):
    scores = json.loads(Path(scores_path).read_text(encoding="utf-8"))
    parks = gpd.read_file(SOURCE, encoding="cp949")
    parks["geometry"] = parks.geometry.make_valid()
    # DAM_DAN is EPSG:5186, so simplify in metres before transforming to degrees.
    parks["geometry"] = parks.geometry.simplify(60, preserve_topology=True)
    parks = parks.to_crs("EPSG:4326")
    features = []
    for _, park in parks.iterrows():
        pid = str(park["DAN_ID"])
        score = scores["parks"][pid]["score"]
        features.append({"type": "Feature", "geometry": mapping(park.geometry), "properties": {
            "id": pid, "name": str(park["DAN_NAME"]), "type": str(park["DANJI_TYPE"]), "score": score,
        }})
    Path(output_path).write_text(json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {len(features):,} industrial park polygons")

if __name__ == "__main__":
    write_park_geojson()
