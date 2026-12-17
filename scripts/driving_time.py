"""Estimated driving-time weights for OSM road-network accessibility."""
from __future__ import annotations

import re

TIME_LIMIT_SECONDS = 20 * 60
CONNECTOR_SPEED_KMH = 30.0
DEFAULT_SPEED_KMH = {
    "motorway": 100, "motorway_link": 60,
    "trunk": 80, "trunk_link": 50,
    "primary": 60, "primary_link": 40,
    "secondary": 50, "secondary_link": 35,
    "tertiary": 40, "tertiary_link": 30,
    "unclassified": 30, "residential": 30,
    "living_street": 10, "service": 20, "road": 30, "track": 20,
}


def _speed_kmh(tags: dict) -> float:
    raw = tags.get("maxspeed")
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else None
    if raw is not None:
        value_text = str(raw).strip().lower()
        match = re.search(r"\d+(?:\.\d+)?", value_text)
        if match:
            value = float(match.group())
            if "mph" in value_text:
                value *= 1.609344
            if value > 0:
                return min(value, 130.0)
    road = tags.get("highway", "residential")
    if isinstance(road, (list, tuple)):
        road = road[0] if road else "residential"
    return float(DEFAULT_SPEED_KMH.get(str(road), 30))


def assign_travel_times(graph) -> None:
    """Attach estimated seconds to every OSM graph edge."""
    if graph.is_multigraph():
        for _, _, _, data in graph.edges(keys=True, data=True):
            speed = _speed_kmh(data)
            data["travel_time"] = float(data.get("length", 0)) / (speed / 3.6)
    else:
        for _, _, data in graph.edges(data=True):
            speed = _speed_kmh(data)
            data["travel_time"] = float(data.get("length", 0)) / (speed / 3.6)


def connector_seconds(distance_m: float) -> float:
    """Convert off-network point-to-road snapping distance to seconds."""
    return float(distance_m) / (CONNECTOR_SPEED_KMH / 3.6)
