"""
models.py
---------
Pydantic models for request/response validation.
Keeps data contracts clean and separate from business logic.
"""

from pydantic import BaseModel, Field, field_validator
from datetime import datetime
from typing import Optional


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------

class LocationPayload(BaseModel):
    """
    Payload sent by a passenger's smartphone when it detects a bus beacon.

    Fields:
        user_id       - Unique identifier for the passenger's device.
        beacon_uuid   - The UUID broadcast by the BLE beacon installed on the bus.
        latitude      - GPS latitude of the passenger at time of detection.
        longitude     - GPS longitude of the passenger at time of detection.
        rssi_strength - Received Signal Strength Indicator (dBm). Closer to 0 = stronger.
        timestamp     - ISO-8601 datetime string of when the reading was taken.
    """
    user_id: str = Field(..., min_length=1, description="Unique passenger device ID")
    beacon_uuid: str = Field(..., min_length=1, description="BLE beacon UUID on the bus")
    latitude: float = Field(..., ge=-90.0, le=90.0, description="GPS latitude")
    longitude: float = Field(..., ge=-180.0, le=180.0, description="GPS longitude")
    rssi_strength: int = Field(..., le=0, description="RSSI in dBm, must be <= 0")
    timestamp: datetime = Field(..., description="ISO-8601 timestamp of the reading")

    @field_validator("beacon_uuid")
    @classmethod
    def beacon_uuid_must_not_be_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("beacon_uuid must not be blank")
        return v.strip().lower()

    model_config = {
        "json_schema_extra": {
            "example": {
                "user_id": "device-abc-123",
                "beacon_uuid": "550e8400-e29b-41d4-a716-446655440000",
                "latitude": 12.9716,
                "longitude": 77.5946,
                "rssi_strength": -65,
                "timestamp": "2026-08-28T09:30:00Z",
            }
        }
    }


# ---------------------------------------------------------------------------
# Response Models
# ---------------------------------------------------------------------------

class LocationAck(BaseModel):
    """Acknowledgment returned after a successful location ping."""
    status: str
    message: str
    beacon_uuid: str


class BusStatus(BaseModel):
    """
    Current status of a specific bus identified by its beacon UUID.

    Fields:
        beacon_uuid         - Bus identifier.
        latest_latitude     - Most recently reported latitude.
        latest_longitude    - Most recently reported longitude.
        last_seen           - Timestamp of the most recent ping.
        estimated_passengers- Count of unique user_ids detected in the last 5 minutes.
        signal_quality      - Human-readable RSSI quality label.
    """
    beacon_uuid: str
    latest_latitude: Optional[float]
    latest_longitude: Optional[float]
    last_seen: Optional[datetime]
    estimated_passengers: int
    signal_quality: Optional[str]


class ErrorResponse(BaseModel):
    """Standard error envelope."""
    error: str
    detail: Optional[str] = None
