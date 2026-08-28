"""
store.py
--------
In-memory data store using Python dictionaries.

Structure:
    _pings: dict[beacon_uuid -> list[PingRecord]]
        Stores every incoming location ping grouped by bus beacon UUID.
        Each PingRecord is a dict with keys:
            user_id, latitude, longitude, rssi_strength, timestamp

Why in-memory?
    Lets you run and test immediately without a database.
    To swap in SQLite/Postgres, replace the functions below with
    SQLAlchemy or raw sqlite3 calls — the router layer stays unchanged.

Thread safety:
    A threading.Lock guards all mutations so the store is safe when
    Uvicorn runs with multiple workers (--workers 1 is the default).
    For multi-process deployments, swap this for Redis or a real DB.
"""

import threading
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional


# ---------------------------------------------------------------------------
# Internal state
# ---------------------------------------------------------------------------

# beacon_uuid (str) -> list of ping dicts, newest last
_pings: Dict[str, List[Dict[str, Any]]] = {}

# Protects _pings from concurrent reads/writes
_lock = threading.Lock()

# How far back we look when counting "active" passengers (minutes)
PASSENGER_WINDOW_MINUTES = 5


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def save_ping(
    beacon_uuid: str,
    user_id: str,
    latitude: float,
    longitude: float,
    rssi_strength: int,
    timestamp: datetime,
) -> None:
    """
    Persist a single location ping for a given bus beacon.
    Creates a new bucket for the beacon if this is its first ping.
    """
    record = {
        "user_id": user_id,
        "latitude": latitude,
        "longitude": longitude,
        "rssi_strength": rssi_strength,
        "timestamp": timestamp,
    }
    with _lock:
        if beacon_uuid not in _pings:
            _pings[beacon_uuid] = []
        _pings[beacon_uuid].append(record)


def get_latest_ping(beacon_uuid: str) -> Optional[Dict[str, Any]]:
    """
    Return the most recent ping for a bus, or None if unknown.
    The 'latest' ping is determined by the timestamp field, not
    insertion order (guards against out-of-order network delivery).
    """
    with _lock:
        records = _pings.get(beacon_uuid)
        if not records:
            return None
        return max(records, key=lambda r: r["timestamp"])


def count_recent_passengers(beacon_uuid: str) -> int:
    """
    Count unique user_ids that pinged this bus within the last
    PASSENGER_WINDOW_MINUTES minutes.

    This is an *estimate* — one device = one passenger.
    RSSI filtering (e.g., ignore pings weaker than -90 dBm) can be
    added here to reduce false positives from distant devices.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=PASSENGER_WINDOW_MINUTES)

    with _lock:
        records = _pings.get(beacon_uuid, [])
        # Normalise timezone awareness before comparison
        recent_users = {
            r["user_id"]
            for r in records
            if _as_utc(r["timestamp"]) >= cutoff
        }
    return len(recent_users)


def known_beacons() -> List[str]:
    """Return all beacon UUIDs that have ever sent a ping."""
    with _lock:
        return list(_pings.keys())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _as_utc(dt: datetime) -> datetime:
    """Ensure a datetime is UTC-aware for comparison."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def rssi_to_quality(rssi: int) -> str:
    """
    Map RSSI dBm value to a human-readable quality label.
    Thresholds are typical BLE indoor values.
    """
    if rssi >= -60:
        return "Excellent"
    elif rssi >= -70:
        return "Good"
    elif rssi >= -80:
        return "Fair"
    else:
        return "Weak"
