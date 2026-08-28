"""
soft_beacon.py
==============
SOFTWARE Beacon Simulator — No Bluetooth Hardware Required
----------------------------------------------------------
Mimics what a BLE-aware passenger app would do:
  - Pretends to "detect" a nearby bus beacon
  - Periodically POSTs a location ping to the transit tracker API
  - Simulates multiple virtual passengers boarding/leaving the bus

This is the fastest way to develop and test the full stack without
any physical hardware or a real Bluetooth adapter.

USAGE
-----
    python soft_beacon.py                             # single bus, single passenger
    python soft_beacon.py --passengers 5 --buses 2   # 5 passengers across 2 buses
    python soft_beacon.py --api http://192.168.1.10:8000  # remote server

PREREQUISITES
-------------
    pip install httpx          # async HTTP client (lightweight)
    # Make sure the FastAPI server is running:
    # uvicorn main:app --reload --port 8000
"""

import asyncio
import argparse
import logging
import random
import sys
import uuid
from datetime import datetime, timezone
from typing import NamedTuple

try:
    import httpx
except ImportError:
    print(
        "\n[ERROR] `httpx` is not installed.\n"
        "Install it with:\n\n"
        "    pip install httpx\n"
    )
    sys.exit(1)

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("soft_beacon")


# ---------------------------------------------------------------------------
# Simulation configuration
# ---------------------------------------------------------------------------

DEFAULT_API_URL = "http://localhost:8000"
PING_INTERVAL_SECONDS = 3          # How often each passenger sends a ping
RSSI_BASE = -60                    # Base RSSI (dBm); closer = stronger signal
RSSI_JITTER = 15                   # Random ±jitter to simulate real-world variation

# Bangalore city centre bounding box — realistic GPS coordinates
LAT_MIN, LAT_MAX = 12.90, 12.99
LON_MIN, LON_MAX = 77.55, 77.65

# Bus routes: each has a fixed UUID (matches what ble_beacon.py broadcasts)
BUS_ROUTES = [
    {"line": "42", "uuid": "12345678-1234-5678-1234-56789abc0042", "name": "Bus Line 42"},
    {"line": "07", "uuid": "12345678-1234-5678-1234-56789abc0007", "name": "Bus Line 7"},
    {"line": "99", "uuid": "12345678-1234-5678-1234-56789abc0099", "name": "Bus Line 99"},
]


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

class VirtualPassenger(NamedTuple):
    """Represents one passenger's smartphone."""
    device_id: str       # Simulated user_id
    bus_uuid: str        # Which bus they're on
    bus_name: str        # Human-readable label for logs


# ---------------------------------------------------------------------------
# Passenger ping sender
# ---------------------------------------------------------------------------

async def send_ping(client: httpx.AsyncClient, passenger: VirtualPassenger, api_url: str) -> None:
    """
    POST /api/location on behalf of one virtual passenger.
    Simulates GPS drift and RSSI variation each call.
    """
    payload = {
        "user_id": passenger.device_id,
        "beacon_uuid": passenger.bus_uuid,
        "latitude": round(random.uniform(LAT_MIN, LAT_MAX), 6),
        "longitude": round(random.uniform(LON_MIN, LON_MAX), 6),
        # RSSI is always ≤ 0 — add jitter but clamp to -100..0
        "rssi_strength": max(-100, min(0, RSSI_BASE - random.randint(0, RSSI_JITTER))),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    try:
        response = await client.post(f"{api_url}/api/location", json=payload, timeout=5.0)
        if response.status_code == 201:
            log.info(
                "✅ Ping sent | bus=%-12s user=%-20s rssi=%ddBm lat=%.4f lon=%.4f",
                passenger.bus_name,
                passenger.device_id[:18],
                payload["rssi_strength"],
                payload["latitude"],
                payload["longitude"],
            )
        else:
            log.warning(
                "⚠️  Unexpected response %d for user=%s: %s",
                response.status_code,
                passenger.device_id,
                response.text,
            )
    except httpx.ConnectError:
        log.error(
            "❌ Cannot connect to %s — is the FastAPI server running?\n"
            "   Start it with: uvicorn main:app --reload --port 8000",
            api_url,
        )
    except httpx.TimeoutException:
        log.warning("⏱  Request timed out for user=%s", passenger.device_id)
    except Exception as exc:
        log.error("Unexpected error sending ping: %s", exc)


async def fetch_bus_status(client: httpx.AsyncClient, beacon_uuid: str, api_url: str) -> None:
    """
    GET /api/bus/{uuid}/status and print a friendly summary.
    Called periodically to show the backend is working.
    """
    try:
        response = await client.get(f"{api_url}/api/bus/{beacon_uuid}/status", timeout=5.0)
        if response.status_code == 200:
            data = response.json()
            log.info(
                "📊 Status | bus=%-38s passengers=%d quality=%-9s lat=%.4f lon=%.4f",
                beacon_uuid,
                data.get("estimated_passengers", 0),
                data.get("signal_quality", "N/A"),
                data.get("latest_latitude") or 0,
                data.get("latest_longitude") or 0,
            )
    except Exception:
        pass  # Status poll is best-effort; ping loop should not be interrupted


# ---------------------------------------------------------------------------
# Per-passenger loop
# ---------------------------------------------------------------------------

async def passenger_loop(
    passenger: VirtualPassenger,
    api_url: str,
    stop_event: asyncio.Event,
) -> None:
    """
    Each passenger runs their own coroutine that pings independently.
    A random initial delay staggers the pings to avoid thundering herd.
    """
    await asyncio.sleep(random.uniform(0, 1.5))   # stagger start

    async with httpx.AsyncClient() as client:
        while not stop_event.is_set():
            await send_ping(client, passenger, api_url)
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=PING_INTERVAL_SECONDS,
                )
            except asyncio.TimeoutError:
                pass   # normal — keep looping


# ---------------------------------------------------------------------------
# Status reporter (runs alongside passenger loops)
# ---------------------------------------------------------------------------

async def status_reporter(
    bus_uuids: list[str],
    api_url: str,
    stop_event: asyncio.Event,
) -> None:
    """Every 10 seconds, fetch status for every simulated bus."""
    await asyncio.sleep(5)  # first report after 5 sec (let pings accumulate)
    async with httpx.AsyncClient() as client:
        while not stop_event.is_set():
            print()
            for buuid in bus_uuids:
                await fetch_bus_status(client, buuid, api_url)
            print()
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=10)
            except asyncio.TimeoutError:
                pass


# ---------------------------------------------------------------------------
# Simulation orchestrator
# ---------------------------------------------------------------------------

def build_passengers(num_passengers: int, num_buses: int) -> list[VirtualPassenger]:
    """
    Create virtual passengers and distribute them across bus routes.

    Each passenger gets a random UUID device_id. In a real system this
    would be the device's advertising identifier or a hashed user token.
    """
    routes = BUS_ROUTES[:num_buses]
    passengers = []
    for i in range(num_passengers):
        route = routes[i % len(routes)]     # round-robin distribution
        passengers.append(VirtualPassenger(
            device_id=f"sim-device-{uuid.uuid4().hex[:12]}",
            bus_uuid=route["uuid"],
            bus_name=route["name"],
        ))
    return passengers


async def run_simulation(num_passengers: int, num_buses: int, api_url: str) -> None:
    """Start all passenger coroutines and the status reporter."""
    passengers = build_passengers(num_passengers, num_buses)
    bus_uuids = list({p.bus_uuid for p in passengers})
    stop_event = asyncio.Event()

    print("\n" + "=" * 65)
    print("  SOFTWARE BEACON SIMULATOR — Crowdsourced Transit Tracker")
    print("=" * 65)
    print(f"  API endpoint  : {api_url}")
    print(f"  Passengers    : {num_passengers} virtual devices")
    print(f"  Buses active  : {num_buses} (of {len(BUS_ROUTES)} available routes)")
    print(f"  Ping interval : {PING_INTERVAL_SECONDS}s per passenger")
    print("  Press Ctrl+C to stop.")
    print("=" * 65 + "\n")

    tasks = [
        asyncio.create_task(passenger_loop(p, api_url, stop_event))
        for p in passengers
    ]
    tasks.append(
        asyncio.create_task(status_reporter(bus_uuids, api_url, stop_event))
    )

    try:
        await asyncio.gather(*tasks)
    except KeyboardInterrupt:
        pass
    finally:
        log.info("Stopping simulation…")
        stop_event.set()
        # Give coroutines a moment to finish cleanly
        await asyncio.sleep(0.5)
        for t in tasks:
            t.cancel()
        log.info("✅ Simulation ended.")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Software BLE Beacon Simulator for Transit Tracker",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python soft_beacon.py
  python soft_beacon.py --passengers 10 --buses 3
  python soft_beacon.py --passengers 1 --api http://192.168.1.5:8000
        """,
    )
    parser.add_argument(
        "--passengers",
        type=int,
        default=3,
        help="Number of virtual passengers to simulate (default: 3)",
    )
    parser.add_argument(
        "--buses",
        type=int,
        default=1,
        choices=range(1, len(BUS_ROUTES) + 1),
        metavar=f"1-{len(BUS_ROUTES)}",
        help=f"Number of bus routes to simulate (1–{len(BUS_ROUTES)}, default: 1)",
    )
    parser.add_argument(
        "--api",
        default=DEFAULT_API_URL,
        help=f"Transit tracker API base URL (default: {DEFAULT_API_URL})",
    )
    return parser.parse_args()


if __name__ == "__main__":
    # -----------------------------------------------------------------------
    # HOW TO RUN (two terminals):
    #
    # Terminal 1 — start the FastAPI server:
    #   uvicorn main:app --reload --port 8000
    #
    # Terminal 2 — run the simulator:
    #   python soft_beacon.py --passengers 5 --buses 2
    # -----------------------------------------------------------------------
    args = parse_args()
    asyncio.run(
        run_simulation(
            num_passengers=args.passengers,
            num_buses=args.buses,
            api_url=args.api.rstrip("/"),
        )
    )
