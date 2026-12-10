"""Integration tests for the Tractive MCPServer tool registration and execution."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

from tractive_mcp.client import TractiveService
from tractive_mcp.server import create_server


async def test_server_registers_all_expected_tools() -> None:
    svc = TractiveService(email="test@example.com", password="secret")
    server = create_server(service=svc)

    tools = await server.list_tools()
    tool_map = {t.name: t for t in tools}

    expected_read = {
        "list_pets",
        "get_pet_location",
        "get_tracker_status",
        "get_position_history",
        "get_health_overview",
        "get_geofences",
    }
    expected_controls = {
        "set_live_tracking",
        "set_buzzer",
        "set_led",
    }
    assert set(tool_map.keys()) == expected_read | expected_controls

    for name in expected_read:
        assert tool_map[name].annotations is not None
        assert tool_map[name].annotations.read_only_hint is True

    for name in expected_controls:
        assert tool_map[name].annotations is not None
        assert tool_map[name].annotations.read_only_hint is False


async def test_call_tool_returns_json() -> None:
    svc = TractiveService(email="test@example.com", password="secret")
    svc.list_pets = AsyncMock(return_value=[{"pet_id": "p1", "name": "Byte", "tracker_id": "t1"}])  # type: ignore[method-assign]
    server = create_server(service=svc)

    result = await server.call_tool("list_pets", {})
    payload = json.loads(result.content[0].text)
    assert payload["count"] == 1
    assert payload["pets"][0]["name"] == "Byte"
