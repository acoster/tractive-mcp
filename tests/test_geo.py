"""Unit tests for geographic and timestamp helpers."""

from __future__ import annotations

import pytest

from tractive_mcp.geo import (
    epoch_to_iso,
    haversine_km,
    normalize_position_segments,
    parse_timestamp,
    summarize_history,
)


def test_haversine_known_distance() -> None:
    # ~1 degree of latitude is ~111.19 km
    dist = haversine_km(37.0, -122.0, 38.0, -122.0)
    assert 111.0 < dist < 111.5
    assert haversine_km(37.7749, -122.4194, 37.7749, -122.4194) == pytest.approx(0.0)


def test_parse_and_format_timestamps() -> None:
    assert parse_timestamp(1700000000) == 1700000000
    assert parse_timestamp("1700000000") == 1700000000
    assert parse_timestamp("2026-12-10T12:00:00Z") == parse_timestamp("2026-12-10T12:00:00+00:00")
    assert epoch_to_iso(0) == "1970-01-01T00:00:00+00:00"
    assert epoch_to_iso(None) is None


def test_normalize_and_summarize_history_downsampling() -> None:
    raw = [
        [
            {"time": 1000 + i * 60, "latlong": [37.77 + i * 0.001, -122.42], "speed": 1.5}
            for i in range(10)
        ]
    ]
    segments = normalize_position_segments(raw)
    assert len(segments) == 1
    assert len(segments[0]) == 10

    summary = summarize_history(segments, max_points=4)
    assert summary["segment_count"] == 1
    assert summary["total_points"] == 10
    assert summary["returned_points"] == 4
    assert summary["downsampled"] is True
    assert summary["total_distance_km"] > 0.9
    assert summary["total_distance_miles"] > 0.5
    assert summary["bounding_box"]["min_latitude"] == pytest.approx(37.77)
    assert summary["bounding_box"]["max_latitude"] == pytest.approx(37.779)
    # Endpoints preserved when downsampling
    assert summary["points"][0]["time"] == 1000
    assert summary["points"][-1]["time"] == 1000 + 9 * 60
