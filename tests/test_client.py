"""Unit tests for TractiveService."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiotractive.exceptions import TractiveError, UnauthorizedError
from aiotractive.models import Trackable

from tractive_mcp.client import (
    TractiveConfigError,
    TractiveReadOnlyError,
    TractiveService,
    TractiveTargetNotFoundError,
    format_tractive_error,
)


def _make_trackable(pet_id: str, name: str, tracker_id: str) -> Trackable:
    return Trackable(
        pet_id=pet_id,
        tracker_id=tracker_id,
        pet_details={
            "_id": pet_id,
            "device_id": tracker_id,
            "details": {
                "name": name,
                "pet_type": "DOG",
                "weight": 18500,
                "gender": "M",
            },
        },
        tracker_details={
            "_id": tracker_id,
            "model_number": "TRDOG6",
            "state": "OPERATIONAL",
            "state_reason": "NONE",
            "charging_state": "NOT_CHARGING",
            "capabilities": ["LIVE_TRACKING", "LED", "BUZZER"],
        },
    )


def _make_mock_client(trackables: list[Trackable]) -> MagicMock:
    client = MagicMock()
    client.async_fetch_trackables = AsyncMock(return_value=trackables)
    client.close = AsyncMock()

    tracker = MagicMock()
    tracker.pos_report = AsyncMock(
        return_value={
            "latlong": [37.7749, -122.4194],
            "pos_uncertainty": 8.5,
            "sensor_used": "GPS",
            "altitude": 15.0,
            "speed": 1.2,
            "time": 1700000000,
            "time_rcvd": 1700000005,
        }
    )
    tracker.hw_info = AsyncMock(
        return_value={
            "battery_level": 84,
            "power_saving_zone_id": None,
            "time": 1700000000,
        }
    )
    tracker.details = AsyncMock(return_value=trackables[0].tracker_details if trackables else {})
    tracker.set_live_tracking_active = AsyncMock(return_value={"pending": True})
    tracker.set_buzzer_active = AsyncMock(return_value={"pending": True})
    tracker.set_led_active = AsyncMock(return_value={"pending": True})
    client.tracker = MagicMock(return_value=tracker)

    pet_obj = MagicMock()
    pet_obj.health_overview = AsyncMock(
        return_value={
            "activity": {"minutesActive": 75, "minutesGoal": 100, "calories": 420},
            "sleep": {"minutesDaySleep": 180, "minutesNightSleep": 480, "minutesCalm": 120},
            "bark": {"status": "NORMAL"},
            "restingHeartRate": {"status": "NORMAL"},
        }
    )
    client.trackable_object = MagicMock(return_value=pet_obj)

    async def api_request(uri: str, params: dict[str, Any] | None = None, **_: Any) -> Any:
        if uri == "platform/geo/address/location":
            return {"street": "Market St", "city": "San Francisco", "country": "US"}
        if uri.endswith("/positions"):
            return [
                [
                    {"time": 1700000000, "latlong": [37.7749, -122.4194]},
                    {"time": 1700000300, "latlong": [37.7760, -122.4180]},
                ]
            ]
        if uri.endswith("/geofences"):
            return [{"_id": "fence_1"}]
        if uri == "geofence/fence_1":
            return {"_id": "fence_1", "name": "Home", "type": "SAFE", "active": True}
        raise AssertionError(f"Unexpected API URI: {uri}")

    client._api = MagicMock()
    client._api.request = AsyncMock(side_effect=api_request)
    return client


async def test_missing_credentials_raises_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRACTIVE_EMAIL", raising=False)
    monkeypatch.delenv("TRACTIVE_PASSWORD", raising=False)
    svc = TractiveService()
    with pytest.raises(TractiveConfigError):
        await svc.list_pets()


async def test_single_pet_auto_resolution_and_location() -> None:
    byte = _make_trackable("pet_1", "Byte", "TRK001")
    client = _make_mock_client([byte])
    svc = TractiveService(client=client)

    pets = await svc.list_pets()
    assert len(pets) == 1
    assert pets[0]["name"] == "Byte"
    assert pets[0]["weight_kg"] == 18.5

    # Omitting pet auto-selects the single pet
    loc = await svc.get_pet_location()
    assert loc["pet_name"] == "Byte"
    assert loc["latitude"] == 37.7749
    assert loc["battery_level"] == 84
    assert loc["address"]["city"] == "San Francisco"
    assert "google.com/maps" in loc["google_maps_url"]


async def test_multi_pet_resolution_by_name_and_id() -> None:
    pets = [
        _make_trackable("pet_1", "Byte", "TRK001"),
        _make_trackable("pet_2", "Pixel", "TRK002"),
    ]
    svc = TractiveService(client=_make_mock_client(pets))

    with pytest.raises(TractiveTargetNotFoundError):
        await svc.resolve_trackable(None)

    assert (await svc.resolve_trackable("byte")).pet_id == "pet_1"
    assert (await svc.resolve_trackable("TRK002")).pet_id == "pet_2"
    assert (await svc.resolve_trackable("pix")).pet_id == "pet_2"

    with pytest.raises(TractiveTargetNotFoundError):
        await svc.resolve_trackable("unknown")


async def test_history_health_geofences_and_controls() -> None:
    byte = _make_trackable("pet_1", "Byte", "TRK001")
    client = _make_mock_client([byte])
    svc = TractiveService(client=client)

    history = await svc.get_position_history("Byte", hours=6)
    assert history["total_points"] == 2
    assert history["total_distance_km"] > 0

    health = await svc.get_health_overview("Byte")
    assert health["health_available"] is True
    assert health["activity"]["goal_progress_pct"] == 75.0
    assert health["sleep"]["minutes_night_sleep"] == 480
    assert "raw" not in health

    health_raw = await svc.get_health_overview("Byte", include_raw=True)
    assert "raw" in health_raw

    fences = await svc.get_geofences("Byte")
    assert fences["count"] == 1
    assert fences["geofences"][0]["name"] == "Home"

    live = await svc.set_live_tracking(True, "Byte")
    assert live["command"] == "live_tracking"
    assert live["requested_active"] is True

    buzzer = await svc.set_buzzer(True, "Byte")
    assert buzzer["command"] == "buzzer"

    led = await svc.set_led(False, "Byte")
    assert led["command"] == "led"


async def test_read_only_blocks_controls() -> None:
    byte = _make_trackable("pet_1", "Byte", "TRK001")
    svc = TractiveService(client=_make_mock_client([byte]), read_only=True)

    with pytest.raises(TractiveReadOnlyError):
        await svc.set_buzzer(True, "Byte")
    with pytest.raises(TractiveReadOnlyError):
        await svc.set_led(True, "Byte")
    with pytest.raises(TractiveReadOnlyError):
        await svc.set_live_tracking(True, "Byte")


def test_format_tractive_error() -> None:
    assert "401" in format_tractive_error(UnauthorizedError())
    assert "Tractive API error" in format_tractive_error(TractiveError("boom"))
