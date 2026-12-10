"""MCP server exposing Tractive GPS pet tracker data and controls."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import sys
from collections.abc import AsyncIterator, Awaitable
from typing import Any

from aiotractive.exceptions import TractiveError
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import __version__
from .client import (
    TractiveConfigError,
    TractiveReadOnlyError,
    TractiveService,
    TractiveTargetNotFoundError,
    format_tractive_error,
)

_LOGGER = logging.getLogger(__name__)

_HANDLED_ERRORS = (
    TractiveError,
    TractiveConfigError,
    TractiveReadOnlyError,
    TractiveTargetNotFoundError,
    ValueError,
)

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

CONTROL_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)


def _to_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=False, default=str)


async def _run_tool(coro: Awaitable[Any]) -> str:
    try:
        return _to_json(await coro)
    except _HANDLED_ERRORS as err:
        return _to_json({"error": format_tractive_error(err)})


def create_server(service: TractiveService | None = None) -> MCPServer:
    """Create and configure the Tractive GPS MCPServer instance."""
    owned_service = service is None
    svc = service or TractiveService()

    @contextlib.asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[dict[str, Any]]:
        try:
            yield {"service": svc}
        finally:
            if owned_service:
                await svc.close()

    mcp = MCPServer(
        name="tractive-mcp",
        title="Tractive GPS",
        version=__version__,
        instructions=(
            "MCP server for Tractive GPS pet trackers. You can pass a pet's name (e.g. 'Byte'), "
            "pet_id, or tracker_id to any pet/tracker tool, or omit it when the account has only "
            "one pet. Call list_pets first if you need to see all available pets and tracker IDs."
        ),
        lifespan=lifespan,
    )

    @mcp.tool(
        title="List Pets & Trackers",
        annotations=READ_ONLY_ANNOTATIONS,
    )
    async def list_pets(refresh: bool = False) -> str:
        """List all pets with assigned Tractive GPS trackers, including profile info and tracker IDs.

        Args:
            refresh: Set to true to bypass the short in-memory cache and re-fetch from Tractive.
        """
        async def _op() -> dict[str, Any]:
            pets = await svc.list_pets(refresh=refresh)
            return {"count": len(pets), "pets": pets}

        return await _run_tool(_op())

    @mcp.tool(
        title="Get Pet Location",
        annotations=READ_ONLY_ANNOTATIONS,
    )
    async def get_pet_location(
        pet: str | None = None,
        include_address: bool = True,
    ) -> str:
        """Get a pet's latest GPS coordinates, accuracy, battery level, address, and map links.

        Args:
            pet: Pet name (case-insensitive), pet_id, or tracker_id. Optional if only one pet exists.
            include_address: Whether to reverse-geocode the coordinates into a street address.
        """
        return await _run_tool(svc.get_pet_location(pet, include_address=include_address))

    @mcp.tool(
        title="Get Tracker Hardware Status",
        annotations=READ_ONLY_ANNOTATIONS,
    )
    async def get_tracker_status(pet: str | None = None) -> str:
        """Get detailed hardware status for a pet's Tractive tracker (battery, charging, firmware, power saving).

        Args:
            pet: Pet name (case-insensitive), pet_id, or tracker_id. Optional if only one pet exists.
        """
        return await _run_tool(svc.get_tracker_status(pet))

    @mcp.tool(
        title="Get Position History",
        annotations=READ_ONLY_ANNOTATIONS,
    )
    async def get_position_history(
        pet: str | None = None,
        hours: float = 24.0,
        start_time: str | None = None,
        end_time: str | None = None,
        max_points: int = 200,
    ) -> str:
        """Get GPS location history and walk/route distance summary over a time range.

        Args:
            pet: Pet name (case-insensitive), pet_id, or tracker_id. Optional if only one pet exists.
            hours: Lookback window in hours when start_time is not provided (default: 24).
            start_time: Optional ISO-8601 timestamp (e.g. '2026-12-10T08:00:00Z') or Unix seconds.
            end_time: Optional ISO-8601 timestamp or Unix seconds (defaults to now).
            max_points: Maximum number of points to return; evenly downsampled if exceeded (default: 200).
        """
        return await _run_tool(
            svc.get_position_history(
                pet,
                hours=hours,
                start_time=start_time,
                end_time=end_time,
                max_points=max_points,
            )
        )

    @mcp.tool(
        title="Get Health & Activity Overview",
        annotations=READ_ONLY_ANNOTATIONS,
    )
    async def get_health_overview(
        pet: str | None = None,
        include_raw: bool = False,
    ) -> str:
        """Get a pet's daily activity, sleep, rest, weight, health alerts, and health indicators.

        Args:
            pet: Pet name (case-insensitive), pet_id, or tracker_id. Optional if only one pet exists.
            include_raw: Include the full raw Tractive APS health payload (including stateTimeline).
        """
        return await _run_tool(svc.get_health_overview(pet, include_raw=include_raw))

    @mcp.tool(
        title="Get Virtual Fences (Geofences)",
        annotations=READ_ONLY_ANNOTATIONS,
    )
    async def get_geofences(pet: str | None = None) -> str:
        """List virtual fences (Safe Zones and No-Go Zones) configured for a pet's tracker.

        Args:
            pet: Pet name (case-insensitive), pet_id, or tracker_id. Optional if only one pet exists.
        """
        return await _run_tool(svc.get_geofences(pet))

    @mcp.tool(
        title="Set Live Tracking Mode",
        annotations=CONTROL_ANNOTATIONS,
    )
    async def set_live_tracking(active: bool, pet: str | None = None) -> str:
        """Enable or disable LIVE GPS tracking mode (updates every 2-3 seconds; uses more battery).

        Args:
            active: True to enable LIVE tracking, False to disable it.
            pet: Pet name (case-insensitive), pet_id, or tracker_id. Optional if only one pet exists.
        """
        return await _run_tool(svc.set_live_tracking(active, pet))

    @mcp.tool(
        title="Set Tracker Buzzer",
        annotations=CONTROL_ANNOTATIONS,
    )
    async def set_buzzer(active: bool, pet: str | None = None) -> str:
        """Turn the tracker's audible buzzer/sound on or off to help locate your pet nearby.

        Args:
            active: True to turn the buzzer on, False to turn it off.
            pet: Pet name (case-insensitive), pet_id, or tracker_id. Optional if only one pet exists.
        """
        return await _run_tool(svc.set_buzzer(active, pet))

    @mcp.tool(
        title="Set Tracker LED Light",
        annotations=CONTROL_ANNOTATIONS,
    )
    async def set_led(active: bool, pet: str | None = None) -> str:
        """Turn the tracker's LED light on or off to spot your pet in the dark.

        Args:
            active: True to turn the LED on, False to turn it off.
            pet: Pet name (case-insensitive), pet_id, or tracker_id. Optional if only one pet exists.
        """
        return await _run_tool(svc.set_led(active, pet))

    return mcp


def main(argv: list[str] | None = None) -> None:
    """CLI entrypoint for running the Tractive GPS MCP server."""
    parser = argparse.ArgumentParser(
        prog="tractive-mcp",
        description="MCP server for Tractive GPS pet trackers",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default="stdio",
        help="MCP transport to use (default: stdio)",
    )
    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default="WARNING",
        help="Logging level written to stderr (default: WARNING)",
    )
    args = parser.parse_args(argv)

    # Always log to stderr so stdout remains clean for stdio JSON-RPC framing.
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    server = create_server()
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
