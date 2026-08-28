"""
router.py
---------
FastAPI APIRouter containing all transit-tracker endpoints.

Endpoints:
    POST /api/location                  - Ingest a location ping from a passenger device.
    GET  /api/bus/{beacon_uuid}/status  - Retrieve latest position + passenger count for a bus.
    GET  /api/buses                     - List all beacons currently tracked (bonus utility).
"""

import logging
from fastapi import APIRouter, HTTPException, status

from models import LocationPayload, LocationAck, BusStatus, ErrorResponse
import store
from noise_filter import pings_from_store, estimate_crowdedness

logger = logging.getLogger(__name__)

# Create a namespaced router; all paths defined here are prefixed with /api
router = APIRouter(prefix="/api", tags=["Transit Tracker"])


# ---------------------------------------------------------------------------
# POST /api/location
# ---------------------------------------------------------------------------

@router.post(
    "/location",
    response_model=LocationAck,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest a passenger location ping",
    responses={422: {"model": ErrorResponse, "description": "Validation error"}},
)
async def ingest_location(payload: LocationPayload) -> LocationAck:
    """
    Accepts a JSON payload from a passenger smartphone.

    The smartphone periodically:
    1. Scans for nearby BLE beacons (installed on buses).
    2. Records the beacon UUID + its own GPS coordinates.
    3. POSTs this payload to the server.

    The server persists the ping and uses it to:
    - Track the bus's real-time location.
    - Estimate how many passengers are aboard.
    """
    logger.info(
        "Ping received | beacon=%s user=%s rssi=%d",
        payload.beacon_uuid,
        payload.user_id,
        payload.rssi_strength,
    )

    # Persist to the in-memory store (swap store.save_ping for a DB call to migrate)
    store.save_ping(
        beacon_uuid=payload.beacon_uuid,
        user_id=payload.user_id,
        latitude=payload.latitude,
        longitude=payload.longitude,
        rssi_strength=payload.rssi_strength,
        timestamp=payload.timestamp,
    )

    return LocationAck(
        status="ok",
        message="Location ping recorded successfully.",
        beacon_uuid=payload.beacon_uuid,
    )


# ---------------------------------------------------------------------------
# GET /api/bus/{beacon_uuid}/status
# ---------------------------------------------------------------------------

@router.get(
    "/bus/{beacon_uuid}/status",
    response_model=BusStatus,
    summary="Get current status of a bus by beacon UUID",
    responses={404: {"model": ErrorResponse, "description": "Beacon not found"}},
)
async def get_bus_status(beacon_uuid: str) -> BusStatus:
    """
    Returns the latest known location and estimated passenger count for a bus.

    Passenger count = number of **unique device IDs** that reported
    this beacon within the last 5 minutes (configurable in store.py).

    Signal quality is derived from the RSSI of the most recent ping.
    """
    # Normalise UUID casing to match how save_ping stores it
    beacon_uuid = beacon_uuid.strip().lower()

    latest = store.get_latest_ping(beacon_uuid)
    if latest is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No data found for beacon '{beacon_uuid}'. "
                   "Ensure at least one ping has been submitted.",
        )

    # Convert store data to PingRecord objects for the noise filter
    raw = store._pings.get(beacon_uuid, [])
    for p in raw:
        p["beacon_uuid"] = beacon_uuid
    
    all_pings = pings_from_store(raw)
    
    # Run the noise filter + crowdedness estimator
    crowdedness_result = estimate_crowdedness(all_pings, beacon_uuid)

    signal_quality = store.rssi_to_quality(latest["rssi_strength"])

    logger.info(
        "Status query | beacon=%s passengers=%d quality=%s",
        beacon_uuid,
        crowdedness_result["passenger_count"],
        signal_quality,
    )

    return BusStatus(
        beacon_uuid=beacon_uuid,
        latest_latitude=latest["latitude"],
        latest_longitude=latest["longitude"],
        last_seen=latest["timestamp"],
        estimated_passengers=crowdedness_result["passenger_count"],
        signal_quality=signal_quality,
        crowdedness_level=crowdedness_result["level"],
    )


# ---------------------------------------------------------------------------
# GET /api/buses  (bonus utility endpoint)
# ---------------------------------------------------------------------------

@router.get(
    "/buses",
    summary="List all tracked bus beacons",
)
async def list_buses() -> dict:
    """Returns all beacon UUIDs the server has ever received a ping for."""
    beacons = store.known_beacons()
    return {"total": len(beacons), "beacons": beacons}
