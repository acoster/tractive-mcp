"""High-level async service wrapping aiotractive for the Tractive MCP server."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from aiotractive import Tractive
from aiotractive.exceptions import (
    BadRequestError,
    ForbiddenError,
    NotFoundError,
    TractiveError,
    UnauthorizedError,
)
from aiotractive.models import Trackable

from .geo import (
    epoch_to_iso,
    normalize_position_segments,
    parse_timestamp,
    summarize_history,
)

_LOGGER = logging.getLogger(__name__)

TRACKABLES_CACHE_TTL_SECONDS = 300.0


class TractiveConfigError(RuntimeError):
    """Raised when Tractive credentials or configuration are missing/invalid."""


class TractiveReadOnlyError(PermissionError):
    """Raised when a control command is attempted in read-only mode."""


class TractiveTargetNotFoundError(LookupError):
    """Raised when a requested pet name, pet ID, or tracker ID cannot be resolved."""


def _is_truthy(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


class TractiveService:
    """Manages a single authenticated aiotractive session and high-level operations."""

    def __init__(
        self,
        email: str | None = None,
        password: str | None = None,
        *,
        read_only: bool | None = None,
        cache_ttl: float = TRACKABLES_CACHE_TTL_SECONDS,
        client: Tractive | None = None,
    ) -> None:
        self._email = email
        self._password = password
        self._read_only_override = read_only
        self._cache_ttl = cache_ttl
        self._client: Tractive | None = client
        self._lock = asyncio.Lock()
        self._trackables: list[Trackable] | None = None
        self._trackables_fetched_at: float = 0.0

    @property
    def read_only(self) -> bool:
        if self._read_only_override is not None:
            return self._read_only_override
        return _is_truthy(os.environ.get("TRACTIVE_READ_ONLY"))

    async def _get_client(self) -> Tractive:
        async with self._lock:
            if self._client is not None:
                return self._client

            email = self._email or os.environ.get("TRACTIVE_EMAIL", "").strip()
            password = self._password or os.environ.get("TRACTIVE_PASSWORD", "")
            if not email or not password:
                raise TractiveConfigError(
                    "Missing Tractive credentials. Set TRACTIVE_EMAIL and TRACTIVE_PASSWORD "
                    "environment variables."
                )
            # Keep fetch_delay small for interactive MCP calls while reusing one session/token.
            self._client = Tractive(email, password, fetch_delay=0.5)
            return self._client

    async def close(self) -> None:
        """Close the underlying aiohttp session if initialized."""
        async with self._lock:
            if self._client is not None:
                await self._client.close()
                self._client = None
                self._trackables = None
                self._trackables_fetched_at = 0.0

    async def _get_trackables(self, *, refresh: bool = False) -> list[Trackable]:
        now = time.monotonic()
        if (
            not refresh
            and self._trackables is not None
            and (now - self._trackables_fetched_at) < self._cache_ttl
        ):
            return self._trackables

        client = await self._get_client()
        trackables = await client.async_fetch_trackables()
        self._trackables = trackables
        self._trackables_fetched_at = time.monotonic()
        return trackables

    async def resolve_trackable(self, pet_or_tracker_id: str | None = None) -> Trackable:
        """Resolve a pet name, pet ID, or tracker ID to a Trackable.

        If ``pet_or_tracker_id`` is omitted and the account has exactly one pet,
        that pet is returned automatically.
        """
        trackables = await self._get_trackables()
        if not trackables:
            raise TractiveTargetNotFoundError(
                "No pets with assigned Tractive trackers were found on this account."
            )

        if not pet_or_tracker_id or not pet_or_tracker_id.strip():
            if len(trackables) == 1:
                return trackables[0]
            choices = ", ".join(f"{t.name} (pet_id={t.pet_id}, tracker_id={t.tracker_id})" for t in trackables)
            raise TractiveTargetNotFoundError(
                f"Multiple pets found ({choices}). Please specify a pet name, pet_id, or tracker_id."
            )

        query = pet_or_tracker_id.strip()
        query_lower = query.lower()

        # 1. Exact ID match
        for t in trackables:
            if query in {t.pet_id, t.tracker_id}:
                return t

        # 2. Exact case-insensitive name match
        name_matches = [t for t in trackables if t.name.lower() == query_lower]
        if len(name_matches) == 1:
            return name_matches[0]
        if len(name_matches) > 1:
            choices = ", ".join(f"{t.name} ({t.pet_id})" for t in name_matches)
            raise TractiveTargetNotFoundError(
                f"Multiple pets named {query!r}: {choices}. Please specify pet_id or tracker_id."
            )

        # 3. Unique substring match on name
        partial_matches = [t for t in trackables if query_lower in t.name.lower()]
        if len(partial_matches) == 1:
            return partial_matches[0]

        available = ", ".join(f"{t.name} (pet_id={t.pet_id}, tracker_id={t.tracker_id})" for t in trackables)
        raise TractiveTargetNotFoundError(
            f"Could not find pet or tracker matching {query!r}. Available: {available}"
        )

    async def list_pets(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        """List all pets with assigned trackers and their profile/tracker summaries."""
        trackables = await self._get_trackables(refresh=refresh)
        results: list[dict[str, Any]] = []
        for t in trackables:
            details = t.pet_details.get("details", {})
            tracker = t.tracker_details
            weight_g = t.weight
            results.append(
                {
                    "pet_id": t.pet_id,
                    "name": t.name,
                    "pet_type": details.get("pet_type"),
                    "breed_ids": details.get("breed_ids"),
                    "gender": details.get("gender"),
                    "birthday": epoch_to_iso(details.get("birthday")),
                    "weight_grams": weight_g,
                    "weight_kg": round(weight_g / 1000.0, 2) if weight_g is not None else None,
                    "tracker_id": t.tracker_id,
                    "tracker_model": tracker.get("model_number") or tracker.get("hw_edition"),
                    "tracker_state": tracker.get("state"),
                    "tracker_state_reason": tracker.get("state_reason"),
                    "charging_state": tracker.get("charging_state"),
                    "capabilities": tracker.get("capabilities"),
                }
            )
        return results

    async def _reverse_geocode(self, lat: float, lon: float) -> dict[str, Any] | None:
        client = await self._get_client()
        try:
            data = await client._api.request(
                "platform/geo/address/location",
                params={"latitude": str(lat), "longitude": str(lon)},
            )
        except TractiveError as err:
            _LOGGER.debug("Reverse geocode failed for (%s, %s): %s", lat, lon, err)
            return None
        return data if isinstance(data, dict) else None

    async def get_pet_location(
        self,
        pet_or_tracker_id: str | None = None,
        *,
        include_address: bool = True,
    ) -> dict[str, Any]:
        """Get the latest GPS location, accuracy, address, and map links for a pet."""
        trackable = await self.resolve_trackable(pet_or_tracker_id)
        client = await self._get_client()
        tracker = client.tracker(trackable.tracker_id)

        pos_report = await tracker.pos_report()
        hw_info = await tracker.hw_info()
        # Reuse recently fetched tracker details to avoid extra API calls & 429 bursts.
        if (time.monotonic() - self._trackables_fetched_at) < 60.0 and trackable.tracker_details:
            tracker_details = trackable.tracker_details
        else:
            tracker_details = await tracker.details()
            trackable.tracker_details = tracker_details

        latlong = pos_report.get("latlong")
        lat: float | None = None
        lon: float | None = None
        if isinstance(latlong, list) and len(latlong) == 2:
            lat, lon = float(latlong[0]), float(latlong[1])

        address = None
        if include_address and lat is not None and lon is not None:
            address = await self._reverse_geocode(lat, lon)

        result: dict[str, Any] = {
            "pet_id": trackable.pet_id,
            "pet_name": trackable.name,
            "tracker_id": trackable.tracker_id,
            "latitude": lat,
            "longitude": lon,
            "altitude_m": pos_report.get("altitude"),
            "speed_mps": pos_report.get("speed"),
            "course_deg": pos_report.get("course"),
            "accuracy_m": pos_report.get("pos_uncertainty"),
            "sensor_used": pos_report.get("sensor_used"),
            "reported_at": epoch_to_iso(pos_report.get("time")),
            "received_at": epoch_to_iso(pos_report.get("time_rcvd")),
            "battery_level": hw_info.get("battery_level"),
            "charging_state": tracker_details.get("charging_state"),
            "tracker_state": tracker_details.get("state"),
            "tracker_state_reason": tracker_details.get("state_reason"),
            "power_saving_zone": hw_info.get("power_saving_zone_id") is not None
            if "power_saving_zone_id" in hw_info
            else None,
        }
        if lat is not None and lon is not None:
            result["google_maps_url"] = f"https://www.google.com/maps?q={lat},{lon}"
            result["openstreetmap_url"] = (
                f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=17/{lat}/{lon}"
            )
        if address is not None:
            result["address"] = address
        return result

    async def get_tracker_status(
        self, pet_or_tracker_id: str | None = None
    ) -> dict[str, Any]:
        """Get detailed hardware, battery, charging, firmware, and power-saving status."""
        trackable = await self.resolve_trackable(pet_or_tracker_id)
        client = await self._get_client()
        tracker = client.tracker(trackable.tracker_id)

        details = await tracker.details()
        trackable.tracker_details = details
        hw_info = await tracker.hw_info()
        return {
            "pet_id": trackable.pet_id,
            "pet_name": trackable.name,
            "tracker_id": trackable.tracker_id,
            "model_number": details.get("model_number"),
            "hw_edition": details.get("hw_edition"),
            "firmware_version": details.get("fw_version") or hw_info.get("fw_version"),
            "state": details.get("state"),
            "state_reason": details.get("state_reason"),
            "charging_state": details.get("charging_state"),
            "battery_level": hw_info.get("battery_level"),
            "battery_state": details.get("battery_state"),
            "battery_save_mode": details.get("battery_save_mode"),
            "power_saving_zone_id": hw_info.get("power_saving_zone_id"),
            "temperature_state": hw_info.get("temperature_state"),
            "clip_mounted_state": details.get("clip_mounted_state"),
            "hw_reported_at": epoch_to_iso(hw_info.get("time")),
            "capabilities": details.get("capabilities"),
        }

    async def get_position_history(
        self,
        pet_or_tracker_id: str | None = None,
        *,
        hours: float = 24.0,
        start_time: str | int | None = None,
        end_time: str | int | None = None,
        max_points: int = 200,
    ) -> dict[str, Any]:
        """Fetch GPS position history over a time window with distance summary."""
        trackable = await self.resolve_trackable(pet_or_tracker_id)
        client = await self._get_client()

        now_ts = int(time.time())
        to_ts = parse_timestamp(end_time) if end_time is not None else now_ts
        if start_time is not None:
            from_ts = parse_timestamp(start_time)
        else:
            if hours <= 0:
                raise ValueError("hours must be greater than 0")
            from_ts = int(to_ts - hours * 3600)

        if from_ts >= to_ts:
            raise ValueError("start_time must be earlier than end_time")

        raw = await client._api.request(
            f"tracker/{trackable.tracker_id}/positions",
            params={
                "time_from": str(from_ts),
                "time_to": str(to_ts),
                "format": "json_segments",
            },
        )
        segments = normalize_position_segments(raw)
        summary = summarize_history(segments, max_points=max_points)

        return {
            "pet_id": trackable.pet_id,
            "pet_name": trackable.name,
            "tracker_id": trackable.tracker_id,
            "time_from": epoch_to_iso(from_ts),
            "time_to": epoch_to_iso(to_ts),
            **summary,
        }

    async def get_health_overview(
        self,
        pet_or_tracker_id: str | None = None,
        *,
        include_raw: bool = False,
    ) -> dict[str, Any]:
        """Get activity, sleep, rest, and health alerts/metrics for a pet."""
        trackable = await self.resolve_trackable(pet_or_tracker_id)
        client = await self._get_client()
        raw = await client.trackable_object(trackable.pet_id).health_overview()

        weight_g = trackable.weight
        if raw is None:
            return {
                "pet_id": trackable.pet_id,
                "pet_name": trackable.name,
                "tracker_id": trackable.tracker_id,
                "health_available": False,
                "weight_grams": weight_g,
                "weight_kg": round(weight_g / 1000.0, 2) if weight_g is not None else None,
                "message": (
                    "Health overview is not available for this pet (tracker model may not "
                    "support health features or subscription may be inactive)."
                ),
            }

        activity = raw.get("activity") or {}
        sleep = raw.get("sleep") or {}
        minutes_active = activity.get("minutesActive")
        daily_goal = activity.get("minutesGoal")
        goal_progress_pct = (
            round((minutes_active / daily_goal) * 100.0, 1)
            if isinstance(minutes_active, (int, float))
            and isinstance(daily_goal, (int, float))
            and daily_goal > 0
            else None
        )

        result: dict[str, Any] = {
            "pet_id": trackable.pet_id,
            "pet_name": trackable.name,
            "tracker_id": trackable.tracker_id,
            "health_available": True,
            "activity_data_synced_at": raw.get("activityDataSyncedAt"),
            "weight_grams": weight_g,
            "weight_kg": round(weight_g / 1000.0, 2) if weight_g is not None else None,
            "activity": {
                "minutes_active": minutes_active,
                "daily_goal_minutes": daily_goal,
                "goal_progress_pct": goal_progress_pct,
                "calories": activity.get("calories"),
            },
            "sleep": {
                "minutes_day_sleep": sleep.get("minutesDaySleep"),
                "minutes_night_sleep": sleep.get("minutesNightSleep"),
                "minutes_rest_calm": sleep.get("minutesCalm"),
            },
            "health_metrics": {
                "bark": raw.get("bark"),
                "scratch": raw.get("scratch"),
                "resting_heart_rate": raw.get("restingHeartRate"),
                "resting_respiratory_rate": raw.get("restingRespiratoryRate"),
            },
            "health_alerts": raw.get("healthAlerts"),
        }
        if include_raw:
            result["raw"] = raw
        return result

    async def get_geofences(
        self, pet_or_tracker_id: str | None = None
    ) -> dict[str, Any]:
        """List virtual fences (Safe Zones / No-Go Zones) configured on a tracker."""
        trackable = await self.resolve_trackable(pet_or_tracker_id)
        client = await self._get_client()

        fence_refs = await client._api.request(
            f"tracker/{trackable.tracker_id}/geofences"
        )
        fences: list[dict[str, Any]] = []
        if isinstance(fence_refs, list):
            for ref in fence_refs:
                if isinstance(ref, dict) and ref.get("_id"):
                    fence_id = ref["_id"]
                    try:
                        detail = await client._api.request(f"geofence/{fence_id}")
                        fences.append(detail if isinstance(detail, dict) else ref)
                    except TractiveError:
                        fences.append(ref)
                elif isinstance(ref, dict):
                    fences.append(ref)

        return {
            "pet_id": trackable.pet_id,
            "pet_name": trackable.name,
            "tracker_id": trackable.tracker_id,
            "count": len(fences),
            "geofences": fences,
        }

    def _ensure_controls_enabled(self) -> None:
        if self.read_only:
            raise TractiveReadOnlyError(
                "Tracker control commands are disabled because TRACTIVE_READ_ONLY is enabled."
            )

    async def set_live_tracking(
        self, active: bool, pet_or_tracker_id: str | None = None
    ) -> dict[str, Any]:
        """Turn live GPS tracking mode on or off for a tracker."""
        self._ensure_controls_enabled()
        trackable = await self.resolve_trackable(pet_or_tracker_id)
        client = await self._get_client()
        response = await client.tracker(trackable.tracker_id).set_live_tracking_active(
            active
        )
        return {
            "pet_id": trackable.pet_id,
            "pet_name": trackable.name,
            "tracker_id": trackable.tracker_id,
            "command": "live_tracking",
            "requested_active": active,
            "response": response,
        }

    async def set_buzzer(
        self, active: bool, pet_or_tracker_id: str | None = None
    ) -> dict[str, Any]:
        """Turn the tracker's audible buzzer/sound on or off."""
        self._ensure_controls_enabled()
        trackable = await self.resolve_trackable(pet_or_tracker_id)
        client = await self._get_client()
        response = await client.tracker(trackable.tracker_id).set_buzzer_active(active)
        return {
            "pet_id": trackable.pet_id,
            "pet_name": trackable.name,
            "tracker_id": trackable.tracker_id,
            "command": "buzzer",
            "requested_active": active,
            "response": response,
        }

    async def set_led(
        self, active: bool, pet_or_tracker_id: str | None = None
    ) -> dict[str, Any]:
        """Turn the tracker's LED light on or off."""
        self._ensure_controls_enabled()
        trackable = await self.resolve_trackable(pet_or_tracker_id)
        client = await self._get_client()
        response = await client.tracker(trackable.tracker_id).set_led_active(active)
        return {
            "pet_id": trackable.pet_id,
            "pet_name": trackable.name,
            "tracker_id": trackable.tracker_id,
            "command": "led",
            "requested_active": active,
            "response": response,
        }


def format_tractive_error(error: Exception) -> str:
    """Format Tractive / configuration errors into clear, safe messages."""
    if isinstance(error, UnauthorizedError):
        return (
            "Tractive authentication failed (401 Unauthorized). Check TRACTIVE_EMAIL and "
            "TRACTIVE_PASSWORD, or wait briefly if Tractive rate-limited login attempts."
        )
    if isinstance(error, ForbiddenError):
        return (
            "Tractive denied access (403 Forbidden). This tracker may require an active "
            "Tractive subscription or different account permissions."
        )
    if isinstance(error, NotFoundError):
        return "Requested Tractive resource was not found (404)."
    if isinstance(error, BadRequestError):
        return "Tractive rejected the request (400 Bad Request). Check the parameters or tracker capabilities."
    if isinstance(error, (TractiveConfigError, TractiveReadOnlyError, TractiveTargetNotFoundError, ValueError)):
        return str(error)
    if isinstance(error, TractiveError):
        return f"Tractive API error: {error}"
    return f"Unexpected error: {error}"
