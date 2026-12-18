# tractive-mcp

An unofficial [Model Context Protocol (MCP)](https://modelcontextprotocol.io) server for **Tractive GPS** pet trackers, built in Python on top of [`aiotractive`](https://github.com/zhulik/aiotractive) (the library backing Home Assistant's Tractive integration) and the official [`mcp`](https://github.com/modelcontextprotocol/python-sdk) SDK.

Ask your AI assistant *"Where is Byte right now?"*, *"How far did we walk in the last 6 hours?"*, *"Did he hit his daily activity goal?"*, or *"Turn on the collar light"*.

> **Disclaimer:** Tractive does not provide an official public API. This project uses the community-maintained `aiotractive` client against Tractive's app endpoints and is not affiliated with Tractive. An active Tractive subscription is required.

---

## Features & Tools

Every pet/tracker tool accepts a **pet name** (case-insensitive, e.g. `"Byte"`), a **`pet_id`**, or a **`tracker_id`** — or can be omitted entirely when your account has a single pet.

### Read-Only Tools
| Tool | Description |
| --- | --- |
| `list_pets` | List all pets with assigned trackers, profile details, weight, and tracker state/capabilities. |
| `get_pet_location` | Latest GPS latitude/longitude, accuracy, speed, altitude, reverse-geocoded street address, battery level, and Google Maps / OpenStreetMap links. |
| `get_tracker_status` | Detailed hardware status: battery level, charging state, firmware, model, power-saving mode/zone, and temperature state. |
| `get_position_history` | GPS route history over a lookback window (`hours`) or explicit `start_time` / `end_time`, with Haversine distance (km & miles), bounding box, and automatic downsampling (`max_points`). |
| `get_health_overview` | Daily active minutes & goal progress, day/night sleep, rest/calm minutes, weight, and health indicators (bark, scratch, resting heart & respiratory rate). |
| `get_geofences` | Virtual fences (Safe Zones and No-Go Zones) configured on the tracker. |

### Tracker Control Tools
*(Disable with `TRACTIVE_READ_ONLY=true` if you want read-only access.)*

| Tool | Description |
| --- | --- |
| `set_live_tracking` | Turn LIVE GPS tracking on/off (updates every 2–3 seconds; increases battery drain). |
| `set_buzzer` | Turn the tracker's audible buzzer/sound on or off. |
| `set_led` | Turn the tracker's LED light on or off. |

---

## Quick Start

### 1. Run with `uvx` (no local clone needed)

```json
{
  "mcpServers": {
    "tractive": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/acoster/tractive-mcp", "tractive-mcp"],
      "env": {
        "TRACTIVE_EMAIL": "you@example.com",
        "TRACTIVE_PASSWORD": "your-password"
      }
    }
  }
}
```

### 2. Run from a local clone

```bash
git clone https://github.com/acoster/tractive-mcp.git
cd tractive-mcp
uv sync
```

Add to your MCP client config (Claude Desktop, Cursor, Antigravity, etc.):

```json
{
  "mcpServers": {
    "tractive": {
      "command": "uv",
      "args": ["--directory", "/path/to/tractive-mcp", "run", "tractive-mcp"],
      "env": {
        "TRACTIVE_EMAIL": "you@example.com",
        "TRACTIVE_PASSWORD": "your-password"
      }
    }
  }
}
```

### Environment Variables

| Variable | Required | Description |
| --- | --- | --- |
| `TRACTIVE_EMAIL` | Yes | Your Tractive account email address. |
| `TRACTIVE_PASSWORD` | Yes | Your Tractive account password. |
| `TRACTIVE_READ_ONLY` | No | Set to `true` / `1` to block `set_live_tracking`, `set_buzzer`, and `set_led`. |

### Transports

By default, `tractive-mcp` runs over `stdio`. You can also run it over Streamable HTTP or SSE:

```bash
uv run tractive-mcp --transport streamable-http
```

---

## Rate Limiting & Session Reuse

Tractive aggressively rate-limits repeated login attempts. `tractive-mcp` keeps a single authenticated `aiotractive` session alive for the lifetime of the server process, reuses the bearer token until 1 hour before expiry, and caches pet/tracker metadata for 5 minutes (bypassable via `list_pets(refresh=true)`).

---

## Development

```bash
uv sync
uv run pytest -v
uv run ruff check src tests
```

## License

Licensed under the [Apache License 2.0](LICENSE).
