"""Geographic and timestamp utilities for Tractive GPS data."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

EARTH_RADIUS_KM = 6371.0088
KM_TO_MILES = 0.6213711922


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in kilometers between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)

    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_KM * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def epoch_to_iso(ts: float | None) -> str | None:
    """Convert a Unix timestamp (seconds) to an ISO-8601 UTC string."""
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=UTC).isoformat()


def parse_timestamp(value: str | float) -> int:
    """Parse an ISO-8601 datetime string or Unix timestamp into integer seconds."""
    if isinstance(value, (int, float)):
        return int(value)
    text = value.strip()
    if text.isdigit():
        return int(text)
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp())


def normalize_position_segments(raw_segments: Any) -> list[list[dict[str, Any]]]:
    """Normalize Tractive `json_segments` position history payload into segments of points."""
    if not isinstance(raw_segments, list):
        return []

    segments: list[list[dict[str, Any]]] = []
    # Tractive returns either a list of segments (list[list[dict]]) or a flat list[dict].
    if raw_segments and isinstance(raw_segments[0], dict):
        raw_iterable: list[Any] = [raw_segments]
    else:
        raw_iterable = raw_segments

    for raw_segment in raw_iterable:
        if not isinstance(raw_segment, list):
            continue
        points: list[dict[str, Any]] = []
        for entry in raw_segment:
            if not isinstance(entry, dict):
                continue
            latlong = entry.get("latlong")
            if isinstance(latlong, list) and len(latlong) == 2:
                lat, lon = float(latlong[0]), float(latlong[1])
            elif "lat" in entry and "lng" in entry:
                lat, lon = float(entry["lat"]), float(entry["lng"])
            else:
                continue

            ts = entry.get("time")
            point: dict[str, Any] = {
                "time": ts,
                "time_iso": epoch_to_iso(ts) if isinstance(ts, (int, float)) else None,
                "latitude": lat,
                "longitude": lon,
            }
            if entry.get("alt") is not None:
                point["altitude_m"] = entry["alt"]
            if entry.get("speed") is not None:
                point["speed_mps"] = entry["speed"]
            if entry.get("pos_uncertainty") is not None:
                point["accuracy_m"] = entry["pos_uncertainty"]
            points.append(point)
        if points:
            segments.append(points)

    return segments


def summarize_history(
    segments: list[list[dict[str, Any]]],
    *,
    max_points: int = 200,
) -> dict[str, Any]:
    """Compute distance/bounding-box summary and optionally downsample points."""
    total_distance_km = 0.0
    total_points = 0
    min_lat = math.inf
    max_lat = -math.inf
    min_lon = math.inf
    max_lon = -math.inf

    all_points: list[dict[str, Any]] = []
    for seg_idx, segment in enumerate(segments):
        total_points += len(segment)
        prev: dict[str, Any] | None = None
        for pt in segment:
            lat = pt["latitude"]
            lon = pt["longitude"]
            min_lat = min(min_lat, lat)
            max_lat = max(max_lat, lat)
            min_lon = min(min_lon, lon)
            max_lon = max(max_lon, lon)
            if prev is not None:
                total_distance_km += haversine_km(
                    prev["latitude"], prev["longitude"], lat, lon
                )
            prev = pt
            all_points.append({"segment": seg_idx, **pt})

    downsampled = False
    returned_points = all_points
    if max_points > 0 and len(all_points) > max_points:
        downsampled = True
        if max_points == 1:
            returned_points = [all_points[-1]]
        else:
            step = (len(all_points) - 1) / (max_points - 1)
            indices = [round(i * step) for i in range(max_points)]
            returned_points = [all_points[i] for i in indices]

    bbox = None
    if total_points > 0:
        bbox = {
            "min_latitude": round(min_lat, 6),
            "max_latitude": round(max_lat, 6),
            "min_longitude": round(min_lon, 6),
            "max_longitude": round(max_lon, 6),
        }

    return {
        "segment_count": len(segments),
        "total_points": total_points,
        "returned_points": len(returned_points),
        "downsampled": downsampled,
        "total_distance_km": round(total_distance_km, 3),
        "total_distance_miles": round(total_distance_km * KM_TO_MILES, 3),
        "bounding_box": bbox,
        "points": returned_points,
    }
