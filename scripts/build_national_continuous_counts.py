"""Count the requested continuous-map facilities around national industrial parks.

This script uses only the Python standard library.  Shapefile data is read from
the supplied ZIP archives through 7-Zip so split ZIP volumes are supported.
Facility points are tested against a 20 km straight-line buffer from each
national industrial-park boundary; facilities inside the park boundary are
reported separately and excluded from the surrounding-facility counts.
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PARKS_PATH = ROOT / "dist" / "data" / "industrial-parks.geo.json"
DISTANCE_M = 20_000
GRID_M = 20_000

FACILITIES = [
    {"id": "rowhouse", "category": "주거시설", "name": "연립주택", "layers": ["N3A_B0010000"], "note": "건물 KIND=BDK002"},
    {"id": "apartment", "category": "주거시설", "name": "아파트", "layers": ["N3A_B0010000"], "note": "건물 KIND=BDK003"},
    {"id": "station", "category": "교통시설", "name": "정거장", "layers": ["N3P_A0131122"], "note": "정거장 점 레이어"},
    {"id": "platform", "category": "교통시설", "name": "승강장", "layers": ["N3A_A0191221"], "note": "승강장 면 레이어"},
    {"id": "parking", "category": "교통시설", "name": "주차장", "layers": ["N3A_C0430000"], "note": "주차장 면 레이어"},
    {"id": "education", "category": "교육시설", "name": "교육연구시설", "layers": ["N3A_B0010000"], "note": "건물 SERV=BDS008"},
    {"id": "care", "category": "보육시설", "name": "노유자시설", "layers": ["N3A_B0010000"], "note": "건물 SERV=BDS009"},
    {"id": "neighborhood", "category": "상업시설", "name": "근린생활시설", "layers": ["N3A_B0010000"], "note": "건물 SERV=BDS002"},
    {"id": "medical", "category": "의료시설", "name": "의료시설", "layers": ["N3A_B0010000"], "note": "건물 SERV=BDS007"},
    {"id": "park", "category": "공원시설", "name": "공원", "layers": ["N3P_C0380000"], "note": "레저 DIVI=PDD014"},
    {"id": "playground", "category": "공원시설", "name": "어린이놀이터", "layers": ["N3P_C0380000"], "note": "레저 DIVI=PDD008"},
    {"id": "culture", "category": "문화·체육시설", "name": "문화집회시설", "layers": ["N3A_B0010000"], "note": "건물 SERV=BDS003"},
    {"id": "sports", "category": "문화·체육시설", "name": "운동시설", "layers": ["N3A_B0010000", "N3P_C0380000"], "note": "건물 SERV=BDS011 및 레저 DIVI=PDD009"},
]
FACILITY_BY_ID = {row["id"]: row for row in FACILITIES}
BUILDING_SERV = {
    "BDS008": "education",
    "BDS009": "care",
    "BDS002": "neighborhood",
    "BDS007": "medical",
    "BDS003": "culture",
    "BDS011": "sports",
}
RECREATION_DIVI = {"PDD014": "park", "PDD008": "playground", "PDD009": "sports"}
BUILDING_KINDS = {"BDK002": "rowhouse", "BDK003": "apartment"}
LAYER_FACILITY = {
    "N3P_A0131122": "station",
    "N3A_A0191221": "platform",
    "N3A_C0430000": "parking",
}


def _read_exact(stream, length: int) -> bytes:
    chunks = []
    remaining = length
    while remaining:
        chunk = stream.read(remaining)
        if not chunk:
            raise EOFError(f"Unexpected end of stream; needed {remaining} more bytes")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _seven_zip() -> str:
    candidates = [
        shutil.which("7z"),
        r"C:\Program Files\NVIDIA Corporation\NVIDIA app\7z.exe",
        r"C:\Program Files\7-Zip\7z.exe",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return str(path)
    raise FileNotFoundError("7-Zip is required to read the supplied split ZIP archives")


def _archive_stream(seven_zip: str, archive: Path, member: str):
    process = subprocess.Popen(
        [seven_zip, "e", "-so", "-y", str(archive), member],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    return process


def _finish_archive_stream(process: subprocess.Popen) -> None:
    if process.stdout:
        process.stdout.read()
        process.stdout.close()
    code = process.wait()
    if code:
        raise RuntimeError(f"7-Zip failed with exit code {code}")


def _dbf_rows(seven_zip: str, archive: Path, stem: str):
    process = _archive_stream(seven_zip, archive, stem + ".dbf")
    try:
        stream = process.stdout
        header = _read_exact(stream, 32)
        row_count = struct.unpack("<I", header[4:8])[0]
        header_length = struct.unpack("<H", header[8:10])[0]
        record_length = struct.unpack("<H", header[10:12])[0]
        field_count = (header_length - 33) // 32
        fields = []
        offset = 1  # dBASE deletion marker
        for _ in range(field_count):
            descriptor = _read_exact(stream, 32)
            field_name = descriptor[:11].split(b"\0", 1)[0].decode("ascii", "replace").strip().upper()
            field_length = descriptor[16]
            fields.append((field_name, offset, field_length))
            offset += field_length
        remainder = header_length - 32 - (field_count * 32)
        if remainder > 0:
            _read_exact(stream, remainder)
        if offset != record_length:
            raise ValueError(f"Invalid DBF field lengths in {archive}: {offset} != {record_length}")
        field_offsets = {name: (start, width) for name, start, width in fields}

        def field(record: bytes, name: str) -> str:
            start, width = field_offsets.get(name, (0, 0))
            if not width:
                return ""
            return record[start : start + width].decode("cp949", "replace").strip().upper()

        for index in range(row_count):
            record = _read_exact(stream, record_length)
            if record[:1] == b"*":
                yield index, None
            else:
                yield index, {
                    "ufid": field(record, "UFID"),
                    "kind": field(record, "KIND"),
                    "serv": field(record, "SERV"),
                    "divi": field(record, "DIVI"),
                }
        _finish_archive_stream(process)
    except Exception:
        if process.poll() is None:
            process.kill()
            process.wait()
        raise


def _shape_point(content: bytes):
    if len(content) < 4:
        return None
    shape_type = struct.unpack_from("<i", content, 0)[0]
    if shape_type == 0:
        return None
    if shape_type in (1, 11, 21):
        if len(content) < 20:
            return None
        return struct.unpack_from("<dd", content, 4)
    if shape_type in (8, 18, 28):
        if len(content) < 40:
            return None
        count = struct.unpack_from("<i", content, 36)[0]
        start = 40
        if count <= 0 or start + count * 16 > len(content):
            return None
        points = [struct.unpack_from("<dd", content, start + index * 16) for index in range(count)]
        return (sum(point[0] for point in points) / count, sum(point[1] for point in points) / count)
    if shape_type in (5, 15, 25, 3, 13, 23):
        if len(content) < 44:
            return None
        part_count, point_count = struct.unpack_from("<ii", content, 36)
        parts_offset = 44
        points_offset = parts_offset + part_count * 4
        if part_count <= 0 or point_count <= 0 or points_offset + point_count * 16 > len(content):
            return None
        starts = list(struct.unpack_from("<" + "i" * part_count, content, parts_offset))
        starts.append(point_count)
        rings = []
        for part_index in range(part_count):
            first = starts[part_index]
            last = starts[part_index + 1]
            points = [
                struct.unpack_from("<dd", content, points_offset + index * 16)
                for index in range(first, last)
            ]
            if len(points) >= 3:
                rings.append(points)
        if not rings:
            return None
        # Building and parking layers are usually single-ring polygons.  Choosing
        # the largest ring also avoids placing a point in a small interior hole.
        return _ring_centroid(max(rings, key=lambda ring: abs(_ring_area2(ring))))
    return None


def _ring_area2(ring) -> float:
    total = 0.0
    for index, point in enumerate(ring):
        other = ring[(index + 1) % len(ring)]
        total += point[0] * other[1] - other[0] * point[1]
    return total


def _ring_centroid(ring):
    area2 = _ring_area2(ring)
    if abs(area2) < 1e-8:
        return (sum(point[0] for point in ring) / len(ring), sum(point[1] for point in ring) / len(ring))
    xsum = ysum = 0.0
    for index, point in enumerate(ring):
        other = ring[(index + 1) % len(ring)]
        cross = point[0] * other[1] - other[0] * point[1]
        xsum += (point[0] + other[0]) * cross
        ysum += (point[1] + other[1]) * cross
    return xsum / (3 * area2), ysum / (3 * area2)


def _shp_points(seven_zip: str, archive: Path, stem: str, row_count: int, selected_rows: set[int]):
    process = _archive_stream(seven_zip, archive, stem + ".shp")
    try:
        stream = process.stdout
        _read_exact(stream, 100)
        for index in range(row_count):
            record_header = _read_exact(stream, 8)
            content_length = struct.unpack_from(">i", record_header, 4)[0] * 2
            if index in selected_rows:
                point = _shape_point(_read_exact(stream, content_length))
                yield index, point
            else:
                remaining = content_length
                while remaining:
                    chunk = stream.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise EOFError("Unexpected end of shapefile geometry stream")
                    remaining -= len(chunk)
        _finish_archive_stream(process)
    except Exception:
        if process.poll() is None:
            process.kill()
            process.wait()
        raise


def _project_lon_lat(lon: float, lat: float):
    """Forward Transverse Mercator for the map's Korea 2000 Unified CRS (EPSG:5179)."""
    a = 6378137.0
    flattening = 1 / 298.257222101
    e2 = flattening * (2 - flattening)
    ep2 = e2 / (1 - e2)
    k0 = 0.9996
    phi = math.radians(lat)
    lam = math.radians(lon)
    lam0 = math.radians(127.5)
    sin_phi = math.sin(phi)
    cos_phi = math.cos(phi)
    tan_phi = math.tan(phi)
    n = a / math.sqrt(1 - e2 * sin_phi * sin_phi)
    t = tan_phi * tan_phi
    c = ep2 * cos_phi * cos_phi
    aa = (lam - lam0) * cos_phi
    easting = 1_000_000 + k0 * n * (
        aa
        + (1 - t + c) * aa**3 / 6
        + (5 - 18 * t + t * t + 72 * c - 58 * ep2) * aa**5 / 120
    )
    def meridional_arc(latitude):
        return a * (
            (1 - e2 / 4 - 3 * e2**2 / 64 - 5 * e2**3 / 256) * latitude
            - (3 * e2 / 8 + 3 * e2**2 / 32 + 45 * e2**3 / 1024) * math.sin(2 * latitude)
            + (15 * e2**2 / 256 + 45 * e2**3 / 1024) * math.sin(4 * latitude)
            - (35 * e2**3 / 3072) * math.sin(6 * latitude)
        )

    m = meridional_arc(phi) - meridional_arc(math.radians(38.0))
    northing = 2_000_000 + k0 * (
        m
        + n
        * tan_phi
        * (
            aa * aa / 2
            + (5 - t + 9 * c + 4 * c * c) * aa**4 / 24
            + (61 - 58 * t + t * t + 600 * c - 330 * ep2) * aa**6 / 720
        )
    )
    return easting, northing


def _geometry_polygons(geometry):
    kind = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if kind == "Polygon":
        return [coords]
    if kind == "MultiPolygon":
        return coords
    return []


def _prepare_parks():
    data = json.loads(PARKS_PATH.read_text(encoding="utf-8"))
    parks = []
    for feature in data["features"]:
        properties = feature.get("properties") or {}
        if str(properties.get("type", "")) != "1":
            continue
        geometry = feature.get("geometry") or {}
        polygons = []
        all_points = []
        for polygon in _geometry_polygons(geometry):
            rings = []
            for ring in polygon:
                projected = [_project_lon_lat(float(point[0]), float(point[1])) for point in ring]
                if len(projected) >= 3:
                    rings.append(projected)
                    all_points.extend(projected)
            if rings:
                polygons.append(rings)
        if not all_points:
            continue
        xs = [point[0] for point in all_points]
        ys = [point[1] for point in all_points]
        parks.append(
            {
                "id": str(properties.get("id", feature.get("id", ""))),
                "name": str(properties.get("name") or properties.get("id") or ""),
                "type": "1",
                "polygons": polygons,
                "bounds": (min(xs), min(ys), max(xs), max(ys)),
                "counts": {facility["id"]: 0 for facility in FACILITIES},
                "internal_counts": 0,
            }
        )
    if len(parks) != 65:
        raise ValueError(f"Expected 65 national industrial parks; got {len(parks)}")
    return parks


def _make_grid(parks, distance_m: int):
    grid = defaultdict(list)
    for park_index, park in enumerate(parks):
        minx, miny, maxx, maxy = park["bounds"]
        for gx in range(math.floor((minx - distance_m) / GRID_M), math.floor((maxx + distance_m) / GRID_M) + 1):
            for gy in range(math.floor((miny - distance_m) / GRID_M), math.floor((maxy + distance_m) / GRID_M) + 1):
                grid[(gx, gy)].append(park_index)
    return grid


def _point_in_ring(x: float, y: float, ring) -> bool:
    inside = False
    previous = ring[-1]
    for current in ring:
        x1, y1 = previous
        x2, y2 = current
        if (y1 > y) != (y2 > y):
            crossing_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < crossing_x:
                inside = not inside
        previous = current
    return inside


def _point_segment_distance2(x: float, y: float, a, b) -> float:
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    length2 = dx * dx + dy * dy
    if not length2:
        return (x - a[0]) ** 2 + (y - a[1]) ** 2
    t = max(0.0, min(1.0, ((x - a[0]) * dx + (y - a[1]) * dy) / length2))
    px = a[0] + t * dx
    py = a[1] + t * dy
    return (x - px) ** 2 + (y - py) ** 2


def _within_park_range(x: float, y: float, park, radius2: float, radius_m: int):
    minx, miny, maxx, maxy = park["bounds"]
    if x < minx - radius_m or x > maxx + radius_m or y < miny - radius_m or y > maxy + radius_m:
        return False, False
    for polygon in park["polygons"]:
        outer = polygon[0]
        if _point_in_ring(x, y, outer):
            inside_hole = any(_point_in_ring(x, y, ring) for ring in polygon[1:])
            if not inside_hole:
                return True, True
    for polygon in park["polygons"]:
        for ring in polygon:
            for index, point in enumerate(ring):
                distance2 = _point_segment_distance2(x, y, point, ring[(index + 1) % len(ring)])
                if distance2 <= radius2:
                    return True, False
    return False, False


def _selected_categories(layer: str, row: dict):
    if layer == "N3A_B0010000":
        result = []
        kind_facility = BUILDING_KINDS.get(row.get("kind", ""))
        serv_facility = BUILDING_SERV.get(row.get("serv", ""))
        if kind_facility:
            result.append(kind_facility)
        if serv_facility:
            result.append(serv_facility)
        return result
    if layer == "N3P_C0380000":
        facility = RECREATION_DIVI.get(row.get("divi", ""))
        return [facility] if facility else []
    facility = LAYER_FACILITY.get(layer)
    return [facility] if facility else []


def _count_facility_point(point, facility_ids, parks, grid, source_counts, radius2, distance_m):
    if point is None:
        return
    x, y = point
    cell = (math.floor(x / GRID_M), math.floor(y / GRID_M))
    for facility_id in facility_ids:
        source_counts[facility_id] += 1
        for park_index in grid.get(cell, ()):
            park = parks[park_index]
            in_range, is_internal = _within_park_range(x, y, park, radius2, distance_m)
            if not in_range:
                continue
            if is_internal:
                park["internal_counts"] += 1
            else:
                park["counts"][facility_id] += 1


def _process_archive(path: Path, layer: str, dbf_member: str, shp_member: str, seven_zip: str, parks, grid, seen_by_facility, source_counts, radius2, distance_m):
    dbf_process = _archive_stream(seven_zip, path, dbf_member)
    try:
        stream = dbf_process.stdout
        header = _read_exact(stream, 32)
        row_count = struct.unpack("<I", header[4:8])[0]
        header_length = struct.unpack("<H", header[8:10])[0]
        record_length = struct.unpack("<H", header[10:12])[0]
        field_count = (header_length - 33) // 32
        fields = []
        offset = 1
        for _ in range(field_count):
            descriptor = _read_exact(stream, 32)
            name = descriptor[:11].split(b"\0", 1)[0].decode("ascii", "replace").strip().upper()
            width = descriptor[16]
            fields.append((name, offset, width))
            offset += width
        remainder = header_length - 32 - field_count * 32
        if remainder > 0:
            _read_exact(stream, remainder)
        field_offsets = {name: (start, width) for name, start, width in fields}

        def value(record, name):
            start, width = field_offsets.get(name, (0, 0))
            if not width:
                return ""
            return record[start : start + width].decode("cp949", "replace").strip().upper()

        shp_process = _archive_stream(seven_zip, path, shp_member)
        shp = shp_process.stdout
        _read_exact(shp, 100)
        for row_index in range(row_count):
            record = _read_exact(stream, record_length)
            shape_header = _read_exact(shp, 8)
            content_length = struct.unpack_from(">i", shape_header, 4)[0] * 2
            if record[:1] == b"*":
                remaining = content_length
                while remaining:
                    chunk = shp.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise EOFError("Unexpected end of deleted feature geometry")
                    remaining -= len(chunk)
                continue
            candidates = _selected_categories(layer, {
                "kind": value(record, "KIND"),
                "serv": value(record, "SERV"),
                "divi": value(record, "DIVI"),
            })
            if not candidates:
                remaining = content_length
                while remaining:
                    chunk = shp.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise EOFError("Unexpected end of feature geometry")
                    remaining -= len(chunk)
                continue
            ufid = value(record, "UFID")
            selected = []
            for facility_id in candidates:
                identity = ufid or f"{path.parent.name}:{layer}:{row_index}"
                if identity in seen_by_facility[facility_id]:
                    continue
                seen_by_facility[facility_id].add(identity)
                selected.append(facility_id)
            if not selected:
                remaining = content_length
                while remaining:
                    chunk = shp.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        raise EOFError("Unexpected end of duplicate feature geometry")
                    remaining -= len(chunk)
                continue
            point = _shape_point(_read_exact(shp, content_length))
            _count_facility_point(point, selected, parks, grid, source_counts, radius2, distance_m)

        _finish_archive_stream(dbf_process)
        _finish_archive_stream(shp_process)
        return row_count
    except Exception:
        if dbf_process.poll() is None:
            dbf_process.kill()
            dbf_process.wait()
        if "shp_process" in locals() and shp_process.poll() is None:
            shp_process.kill()
            shp_process.wait()
        raise


def _archive_shape_pairs(seven_zip: str, archive: Path, layer: str):
    result = subprocess.run(
        [seven_zip, "l", "-slt", "-sccUTF-8", str(archive)],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"7-Zip could not list {archive.name} (exit {result.returncode})")
    members = []
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        if not line.startswith("Path = "):
            continue
        member = line[7:].strip()
        basename = member.replace("\\", "/").rsplit("/", 1)[-1]
        if basename.lower().startswith(layer.lower()) and basename.lower().endswith(".dbf"):
            shape_member = member[:-4] + ".shp"
            members.append((member, shape_member))
    return members


def build_year(year: int, distance_m: int):
    source_root = ROOT / "data" / f"연속수치-{year}"
    if not source_root.is_dir():
        raise FileNotFoundError(source_root)
    parks = _prepare_parks()
    grid = _make_grid(parks, distance_m)
    seen_by_facility = defaultdict(set)
    source_counts = Counter()
    layer_rows = Counter()
    layer_archive_count = Counter()
    layer_regions = defaultdict(set)
    seven_zip = _seven_zip()
    patterns = {
        "N3A_B0010000": "*_N3A_B0010000.zip",
        "N3P_A0131122": "*_N3P_A0131122.zip",
        "N3A_A0191221": "*_N3A_A0191221.zip",
        "N3A_C0430000": "*_N3A_C0430000.zip",
        "N3P_C0380000": "*_N3P_C0380000.zip",
    }
    archive_paths = []
    for layer, pattern in patterns.items():
        for filename in sorted(source_root.rglob(pattern)):
            archive_paths.append((layer, filename))
    if not archive_paths:
        raise FileNotFoundError(f"No continuous-map ZIP layers were found under {source_root}")
    archives = []
    for layer, filename in archive_paths:
        pairs = _archive_shape_pairs(seven_zip, filename, layer)
        if not pairs:
            print(f"  Skipping empty source archive: {filename.name}", flush=True)
            continue
        for dbf_member, shp_member in pairs:
            archives.append((layer, filename, dbf_member, shp_member))
    radius2 = distance_m * distance_m
    print(f"{year}: reading {len(archives)} shapefile sets in {len(archive_paths)} ZIP archives for {len(parks)} national parks", flush=True)
    counted_archives = set()
    for archive_number, (layer, path, dbf_member, shp_member) in enumerate(archives, start=1):
        count = _process_archive(path, layer, dbf_member, shp_member, seven_zip, parks, grid, seen_by_facility, source_counts, radius2, distance_m)
        layer_rows[layer] += count
        archive_key = (layer, str(path.resolve()))
        if archive_key not in counted_archives:
            layer_archive_count[layer] += 1
            counted_archives.add(archive_key)
        layer_regions[layer].add(path.parent.name)
        print(
            f"  [{archive_number}/{len(archives)}] {path.parent.name}/{layer}/{Path(dbf_member).name}: {count:,} source rows",
            flush=True,
        )

    output = {
        "source": {
            "year": year,
            "park_selection": "DANJI_TYPE=1 (65 national industrial parks)",
            "facility_source": f"data/연속수치-{year}",
            "facility_layers": {layer: {"archive_count": int(layer_archive_count[layer]), "regions": sorted(regions), "source_rows": int(layer_rows[layer])} for layer, regions in layer_regions.items()},
            "distance_m": distance_m,
            "distance_method": "straight-line distance from the industrial-park polygon boundary in EPSG:5179; facilities inside the park boundary excluded",
            "facility_point_method": "shapefile points as-is; polygon feature centroids computed from the largest ring",
        },
        "facilities": [
            {
                "id": facility["id"],
                "category": facility["category"],
                "name": facility["name"],
                "source_rows": int(source_counts[facility["id"]]),
                "source_status": "포함" if source_counts[facility["id"]] else "원자료에서 확인되지 않음",
                "source_note": facility["note"],
            }
            for facility in FACILITIES
        ],
        "parks": {
            park["id"]: {
                "name": park["name"],
                "type": "1",
                "counts": park["counts"],
                "internal_facility_count": park["internal_counts"],
            }
            for park in parks
        },
    }
    output_path = ROOT / "dist" / "data" / f"national-continuous-{year}-counts.json"
    output_path.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {output_path}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, choices=(2015, 2024), help="Build one year (default: both)")
    parser.add_argument("--distance-m", type=int, default=DISTANCE_M, help="Straight-line boundary distance in meters")
    args = parser.parse_args()
    years = [args.year] if args.year else [2015, 2024]
    for year in years:
        build_year(year, args.distance_m)


if __name__ == "__main__":
    main()
