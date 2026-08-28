"""
test_api.py
-----------
Automated tests using FastAPI's built-in TestClient (no server needed).

Run with:
    pip install httpx pytest
    pytest test_api.py -v
"""

import pytest
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)

BEACON = "550e8400-e29b-41d4-a716-446655440000"
PING_PAYLOAD = {
    "user_id": "device-test-001",
    "beacon_uuid": BEACON,
    "latitude": 12.9716,
    "longitude": 77.5946,
    "rssi_strength": -65,
    "timestamp": "2026-08-28T09:30:00Z",
}


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------

def test_health_check():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "healthy"


# ---------------------------------------------------------------------------
# POST /api/location
# ---------------------------------------------------------------------------

def test_ingest_location_success():
    resp = client.post("/api/location", json=PING_PAYLOAD)
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "ok"
    assert body["beacon_uuid"] == BEACON.lower()


def test_ingest_location_invalid_rssi():
    """RSSI must be <= 0 (negative dBm)."""
    bad = {**PING_PAYLOAD, "rssi_strength": 10}
    resp = client.post("/api/location", json=bad)
    assert resp.status_code == 422


def test_ingest_location_invalid_latitude():
    """Latitude must be in [-90, 90]."""
    bad = {**PING_PAYLOAD, "latitude": 999.0}
    resp = client.post("/api/location", json=bad)
    assert resp.status_code == 422


def test_ingest_location_missing_field():
    """user_id is required."""
    bad = {k: v for k, v in PING_PAYLOAD.items() if k != "user_id"}
    resp = client.post("/api/location", json=bad)
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# GET /api/bus/{beacon_uuid}/status
# ---------------------------------------------------------------------------

def test_get_bus_status_not_found():
    resp = client.get("/api/bus/unknown-beacon-xyz/status")
    assert resp.status_code == 404


def test_get_bus_status_after_ping():
    # First, submit a ping
    client.post("/api/location", json=PING_PAYLOAD)

    resp = client.get(f"/api/bus/{BEACON}/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["beacon_uuid"] == BEACON.lower()
    assert body["latest_latitude"] == pytest.approx(12.9716)
    assert body["latest_longitude"] == pytest.approx(77.5946)
    assert body["estimated_passengers"] >= 1
    assert body["signal_quality"] in ("Excellent", "Good", "Fair", "Weak")


def test_multiple_users_counted():
    """Two distinct user_ids should count as 2 passengers."""
    beacon = "aaaabbbb-cccc-dddd-eeee-ffffffffffff"
    for uid in ["user-A", "user-B"]:
        client.post("/api/location", json={**PING_PAYLOAD, "beacon_uuid": beacon, "user_id": uid})

    resp = client.get(f"/api/bus/{beacon}/status")
    assert resp.json()["estimated_passengers"] == 2


def test_same_user_counted_once():
    """Duplicate pings from the same user_id must not inflate the count."""
    beacon = "11112222-3333-4444-5555-666677778888"
    for _ in range(5):
        client.post("/api/location", json={**PING_PAYLOAD, "beacon_uuid": beacon})

    resp = client.get(f"/api/bus/{beacon}/status")
    assert resp.json()["estimated_passengers"] == 1


# ---------------------------------------------------------------------------
# GET /api/buses
# ---------------------------------------------------------------------------

def test_list_buses():
    resp = client.get("/api/buses")
    assert resp.status_code == 200
    body = resp.json()
    assert "beacons" in body
    assert "total" in body
    assert isinstance(body["beacons"], list)
