"""
noise_filter.py
===============
Signal Processing Pipeline — Crowdsourced Transit Tracker
----------------------------------------------------------
Filters noisy BLE + GPS pings to separate genuine bus passengers from
pedestrians standing near the bus (e.g., at a red light or bus stop).

PIPELINE STAGES (applied in order per user)
────────────────────────────────────────────
Stage 0 — Window clipping      : discard pings outside the analysis window
Stage 1 — Minimum ping gate    : require ≥ MIN_PINGS readings (1 ping = not a passenger)
Stage 2 — Median RSSI filter   : smooth impulsive RSSI spikes
Stage 3 — RSSI drop detector   : flag rapid signal loss (user walked away from bus)
Stage 4 — RSSI stability gate  : high std-dev = intermittent contact = pedestrian
Stage 5 — GPS drift analysis   : user's GPS is static while bus centroid moves = pedestrian

Each stage emits a labelled rejection reason so you can tune thresholds by
inspecting FilterResult.rejections on real-world data.

USAGE
─────
    from noise_filter import PingRecord, filter_pings, estimate_crowdedness

    result = estimate_crowdedness(pings, beacon_uuid="12345678-...-0042")
    print(result)  # { "beacon_uuid": ..., "level": "Moderate", ... }

TUNING GUIDE
────────────
    All thresholds live in FilterConfig. Construct a custom config and pass
    it to filter_pings() to experiment without touching module constants.

        cfg = FilterConfig(rssi_drop_threshold_dbm=25, min_pings=3)
        result = filter_pings(pings, beacon_uuid, config=cfg)
"""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional


# ─────────────────────────────────────────────────────────────────────────────
# Data structures
# ─────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class PingRecord:
    """
    One location ping from a passenger device.
    Mirrors the FastAPI LocationPayload / SQLite row exactly.
    """
    user_id: str
    beacon_uuid: str
    latitude: float
    longitude: float
    rssi_strength: int           # dBm, always ≤ 0
    timestamp: datetime

    def __post_init__(self) -> None:
        if self.rssi_strength > 0:
            raise ValueError(f"rssi_strength must be ≤ 0, got {self.rssi_strength}")
        # Normalise timestamp to UTC-aware for safe arithmetic
        if self.timestamp.tzinfo is None:
            object.__setattr__(
                self, "timestamp",
                self.timestamp.replace(tzinfo=timezone.utc),
            )


@dataclass
class FilterConfig:
    """
    All tunable thresholds in one place.
    Adjust these based on your beacon hardware and deployment environment.
    """
    # ── Stage 0 — time window ─────────────────────────────────────────────
    window_minutes: int = 2          # how far back to look for pings

    # ── Stage 1 — minimum pings ───────────────────────────────────────────
    min_pings: int = 3               # reject users with fewer pings (noise)

    # ── Stage 2 — median filter window ───────────────────────────────────
    # Odd number; larger = smoother but more latency
    median_window_size: int = 5

    # ── Stage 3 — RSSI drop detection ────────────────────────────────────
    # If RSSI drops by this many dBm within rssi_drop_window_seconds → reject
    rssi_drop_threshold_dbm: int = 20
    rssi_drop_window_seconds: int = 30

    # ── Stage 4 — RSSI stability gate ────────────────────────────────────
    # Standard deviation of smoothed RSSI values.
    # A passenger in a metal bus has a reasonably stable reading.
    # A pedestrian passing by shows high variance.
    max_rssi_std_dev: float = 12.0

    # ── Stage 5 — GPS drift vs bus movement ──────────────────────────────
    # If bus moves more than this (metres) but user's GPS barely moves → reject
    bus_movement_threshold_m: float = 25.0
    user_static_threshold_m: float = 10.0   # "static" if moved less than this


@dataclass
class UserFilterResult:
    """Outcome of the filter pipeline for a single user."""
    user_id: str
    ping_count: int
    is_valid: bool
    rejection_stage: Optional[str] = None
    rejection_reason: Optional[str] = None
    smoothed_rssi_mean: Optional[float] = None
    smoothed_rssi_std: Optional[float] = None
    user_gps_displacement_m: Optional[float] = None


@dataclass
class FilterResult:
    """Aggregated result across all users for one beacon."""
    beacon_uuid: str
    window_start: datetime
    window_end: datetime
    total_users_seen: int
    valid_user_ids: list[str]
    rejections: list[UserFilterResult]


# ─────────────────────────────────────────────────────────────────────────────
# Geometry helpers
# ─────────────────────────────────────────────────────────────────────────────

def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Great-circle distance between two GPS coordinates (decimal degrees).
    Returns distance in metres using the standard Haversine formula.
    Error ≈ 0.3% — accurate enough for transit-scale distances.
    """
    R = 6_371_000.0  # Earth mean radius (metres)
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _centroid(pings: list[PingRecord]) -> tuple[float, float]:
    """Arithmetic mean of (latitude, longitude) for a list of pings."""
    lats = [p.latitude for p in pings]
    lons = [p.longitude for p in pings]
    return (sum(lats) / len(lats), sum(lons) / len(lons))


# ─────────────────────────────────────────────────────────────────────────────
# Signal processing helpers
# ─────────────────────────────────────────────────────────────────────────────

def _median_smooth(values: list[int], window: int) -> list[float]:
    """
    1-D median filter — the best pre-processor for impulsive RSSI noise.
    Edge values are padded by replicating the boundary element.

    Example:
        Input : [-60, -61, -90, -62, -60]  (the -90 is a multipath spike)
        Output: [-60, -61, -62, -62, -60]  (spike removed)
    """
    half = window // 2
    padded = [values[0]] * half + list(values) + [values[-1]] * half
    return [
        statistics.median(padded[i : i + window])
        for i in range(len(values))
    ]


def _detect_rssi_drop(
    pings: list[PingRecord],
    smoothed: list[float],
    drop_threshold: int,
    window_secs: int,
) -> Optional[str]:
    """
    Scan consecutive ping pairs for a rapid RSSI drop.
    Returns a human-readable reason string if a drop is found, else None.

    A drop of ≥ drop_threshold dBm within window_secs seconds is strong
    evidence the user moved away from the beacon mid-recording
    (e.g., bus pulled away from a bus stop while they stayed behind).
    """
    for i in range(len(pings) - 1):
        dt_secs = (pings[i + 1].timestamp - pings[i].timestamp).total_seconds()
        if 0 < dt_secs <= window_secs:
            delta = smoothed[i + 1] - smoothed[i]   # negative = weaker
            if delta <= -drop_threshold:
                return (
                    f"RSSI dropped {abs(delta):.1f} dBm in {dt_secs:.0f}s "
                    f"(threshold: {drop_threshold} dBm / {window_secs}s)"
                )
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Bus movement estimator
# ─────────────────────────────────────────────────────────────────────────────

def _estimate_bus_displacement(all_pings_in_window: list[PingRecord]) -> float:
    """
    Estimate how far the bus moved during the analysis window.

    Method: compare the GPS centroid of the *first half* of the time window
    to the centroid of the *second half*. Using centroids of many devices
    cancels out individual GPS noise (law of large numbers).

    Returns displacement in metres. Returns 0.0 if fewer than 4 pings.
    """
    if len(all_pings_in_window) < 4:
        return 0.0

    sorted_pings = sorted(all_pings_in_window, key=lambda p: p.timestamp)
    mid = len(sorted_pings) // 2
    first_half = sorted_pings[:mid]
    second_half = sorted_pings[mid:]

    lat1, lon1 = _centroid(first_half)
    lat2, lon2 = _centroid(second_half)

    return haversine_distance(lat1, lon1, lat2, lon2)


# ─────────────────────────────────────────────────────────────────────────────
# User GPS displacement
# ─────────────────────────────────────────────────────────────────────────────

def _user_gps_displacement(pings: list[PingRecord]) -> float:
    """
    Total distance the user's GPS moved from their first to last ping (metres).
    For a pedestrian frozen at a red light, this is near zero.
    For a true passenger, this tracks with the bus movement.
    """
    sorted_pings = sorted(pings, key=lambda p: p.timestamp)
    first, last = sorted_pings[0], sorted_pings[-1]
    return haversine_distance(
        first.latitude, first.longitude,
        last.latitude,  last.longitude,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Core filter function
# ─────────────────────────────────────────────────────────────────────────────

def filter_pings(
    pings: list[PingRecord],
    beacon_uuid: str,
    config: Optional[FilterConfig] = None,
    reference_time: Optional[datetime] = None,
) -> FilterResult:
    """
    Run the full noise-filtering pipeline for a single bus beacon.

    Parameters
    ----------
    pings          : All raw pings in the data store (can mix multiple beacons).
    beacon_uuid    : Target bus UUID to analyse.
    config         : Tuning parameters (uses FilterConfig defaults if None).
    reference_time : "now" for window calculations (use in tests to freeze time).

    Returns
    -------
    FilterResult with valid_user_ids and per-user rejection details.
    """
    cfg = config or FilterConfig()
    now = reference_time or datetime.now(timezone.utc)
    window_start = now - timedelta(minutes=cfg.window_minutes)

    # ── Stage 0: clip to window & filter by beacon ────────────────────────
    target_uuid = beacon_uuid.strip().lower()
    window_pings = [
        p for p in pings
        if p.beacon_uuid.lower() == target_uuid
        and p.timestamp >= window_start
    ]

    # Group by user
    by_user: dict[str, list[PingRecord]] = defaultdict(list)
    for ping in window_pings:
        by_user[ping.user_id].append(ping)

    # Pre-compute bus displacement (uses ALL users' pings as ensemble)
    bus_displacement_m = _estimate_bus_displacement(window_pings)

    valid_user_ids: list[str] = []
    rejections: list[UserFilterResult] = []

    for user_id, user_pings in by_user.items():
        user_pings_sorted = sorted(user_pings, key=lambda p: p.timestamp)
        n = len(user_pings_sorted)
        rssi_raw = [p.rssi_strength for p in user_pings_sorted]

        result = UserFilterResult(user_id=user_id, ping_count=n, is_valid=True)

        # ── Stage 1: minimum ping gate ────────────────────────────────────
        if n < cfg.min_pings:
            result.is_valid = False
            result.rejection_stage = "Stage 1 — Min pings"
            result.rejection_reason = (
                f"Only {n} ping(s) in window (need ≥ {cfg.min_pings}). "
                "Likely a momentary drive-by detection."
            )
            rejections.append(result)
            continue

        # ── Stage 2: median RSSI smoothing ────────────────────────────────
        # Smooth before further analysis to remove multipath spikes
        win = min(cfg.median_window_size, n if n % 2 == 1 else n - 1)
        win = max(win, 1)
        smoothed = _median_smooth(rssi_raw, win)

        # ── Stage 3: RSSI drop detection ──────────────────────────────────
        drop_reason = _detect_rssi_drop(
            user_pings_sorted, smoothed,
            cfg.rssi_drop_threshold_dbm,
            cfg.rssi_drop_window_seconds,
        )
        if drop_reason:
            result.is_valid = False
            result.rejection_stage = "Stage 3 — RSSI drop"
            result.rejection_reason = drop_reason
            rejections.append(result)
            continue

        # ── Stage 4: RSSI stability gate ──────────────────────────────────
        rssi_std = statistics.stdev(smoothed) if len(smoothed) > 1 else 0.0
        rssi_mean = statistics.mean(smoothed)
        result.smoothed_rssi_mean = round(rssi_mean, 2)
        result.smoothed_rssi_std = round(rssi_std, 2)

        if rssi_std > cfg.max_rssi_std_dev:
            result.is_valid = False
            result.rejection_stage = "Stage 4 — RSSI instability"
            result.rejection_reason = (
                f"RSSI std dev {rssi_std:.1f} dBm exceeds threshold "
                f"{cfg.max_rssi_std_dev} dBm. Intermittent signal "
                "(pedestrian walking near bus, not aboard)."
            )
            rejections.append(result)
            continue

        # ── Stage 5: GPS drift vs bus movement ────────────────────────────
        user_displacement = _user_gps_displacement(user_pings_sorted)
        result.user_gps_displacement_m = round(user_displacement, 2)

        # Only apply this check if the bus demonstrably moved
        if bus_displacement_m >= cfg.bus_movement_threshold_m:
            if user_displacement < cfg.user_static_threshold_m:
                result.is_valid = False
                result.rejection_stage = "Stage 5 — GPS drift"
                result.rejection_reason = (
                    f"Bus moved {bus_displacement_m:.1f} m but user GPS "
                    f"moved only {user_displacement:.1f} m "
                    f"(threshold: {cfg.user_static_threshold_m} m). "
                    "User likely stationary (pedestrian at bus stop / red light)."
                )
                rejections.append(result)
                continue

        # ── Passed all stages ─────────────────────────────────────────────
        valid_user_ids.append(user_id)

    return FilterResult(
        beacon_uuid=target_uuid,
        window_start=window_start,
        window_end=now,
        total_users_seen=len(by_user),
        valid_user_ids=valid_user_ids,
        rejections=rejections,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Crowdedness Estimator
# ─────────────────────────────────────────────────────────────────────────────

# Crowdedness bands — adjust to match your vehicle capacity
_CROWDEDNESS_BANDS: list[tuple[int, int, str]] = [
    (0,  10, "Light"),
    (11, 30, "Moderate"),
    (31, int(1e9), "Full"),
]


def _classify_crowdedness(count: int) -> str:
    for low, high, label in _CROWDEDNESS_BANDS:
        if low <= count <= high:
            return label
    return "Unknown"


def estimate_crowdedness(
    pings: list[PingRecord],
    beacon_uuid: str,
    config: Optional[FilterConfig] = None,
    reference_time: Optional[datetime] = None,
) -> dict:
    """
    Estimate real-time crowdedness for a bus identified by beacon_uuid.

    This is the main public API for the crowdedness estimation feature.

    Parameters
    ----------
    pings          : All raw pings in the data store.
    beacon_uuid    : UUID of the bus beacon to analyse.
    config         : Optional tuning parameters.
    reference_time : Override "now" (useful in tests / replays).

    Returns
    -------
    JSON-serialisable dict, e.g.:
    {
        "beacon_uuid": "12345678-...",
        "passenger_count": 17,
        "level": "Moderate",
        "window_minutes": 2,
        "analysis": {
            "total_devices_seen": 22,
            "valid_passengers": 17,
            "rejected_devices": 5,
            "rejection_breakdown": {
                "Stage 1 — Min pings": 2,
                "Stage 3 — RSSI drop": 1,
                "Stage 5 — GPS drift": 2
            }
        }
    }

    Notes
    -----
    - "passenger_count" = unique valid user_ids within the time window.
    - "level" uses three bands (Light / Moderate / Full) that model typical
      urban bus capacity. Adjust _CROWDEDNESS_BANDS for your fleet.
    - All filter details are included in "analysis" for observability.
    """
    cfg = config or FilterConfig()
    result = filter_pings(pings, beacon_uuid, config=cfg, reference_time=reference_time)

    count = len(result.valid_user_ids)
    level = _classify_crowdedness(count)

    # Rejection breakdown by stage
    breakdown: dict[str, int] = defaultdict(int)
    for r in result.rejections:
        if r.rejection_stage:
            breakdown[r.rejection_stage] += 1

    return {
        "beacon_uuid": result.beacon_uuid,
        "passenger_count": count,
        "level": level,
        "window_minutes": cfg.window_minutes,
        "analysis": {
            "total_devices_seen": result.total_users_seen,
            "valid_passengers": count,
            "rejected_devices": len(result.rejections),
            "rejection_breakdown": dict(breakdown),
            "bus_movement_estimated_m": round(
                _estimate_bus_displacement(
                    [p for p in pings if p.beacon_uuid.lower() == beacon_uuid.lower()]
                ),
                1,
            ),
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# FastAPI integration helper
# ─────────────────────────────────────────────────────────────────────────────

def pings_from_store(store_data: list[dict]) -> list[PingRecord]:
    """
    Convert raw dicts from the in-memory store (store.py) into PingRecord objects.
    Use this as an adapter between the existing backend and this module.

    Example:
        from store import _pings
        from noise_filter import pings_from_store, estimate_crowdedness

        all_pings = pings_from_store(
            [p for records in _pings.values() for p in records]
        )
        result = estimate_crowdedness(all_pings, beacon_uuid)
    """
    records = []
    for d in store_data:
        ts = d["timestamp"]
        if isinstance(ts, str):
            ts = datetime.fromisoformat(ts)
        records.append(PingRecord(
            user_id=d["user_id"],
            beacon_uuid=d.get("beacon_uuid", ""),
            latitude=d["latitude"],
            longitude=d["longitude"],
            rssi_strength=d["rssi_strength"],
            timestamp=ts,
        ))
    return records


# ─────────────────────────────────────────────────────────────────────────────
# CLI demo
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Quick sanity check with synthetic data
    from datetime import timezone
    import random

    BUS_UUID = "12345678-1234-5678-1234-56789abc0042"
    NOW = datetime(2026, 8, 28, 9, 0, 0, tzinfo=timezone.utc)

    def make_ping(user: str, rssi: int, lat: float, lon: float, offset_secs: int) -> PingRecord:
        return PingRecord(
            user_id=user,
            beacon_uuid=BUS_UUID,
            latitude=lat,
            longitude=lon,
            rssi_strength=rssi,
            timestamp=NOW - timedelta(seconds=offset_secs),
        )

    # Simulate a bus travelling ~50 m north over 2 minutes
    bus_lats = [12.9716 + i * 0.0003 for i in range(10)]  # moving north

    pings: list[PingRecord] = []

    # ── Real passengers (5): stable RSSI, moving GPS ─────────────────────
    for uid in [f"passenger-{i}" for i in range(5)]:
        for i, lat in enumerate(bus_lats):
            pings.append(make_ping(uid, -65 + random.randint(-4, 4), lat, 77.5946, 110 - i * 11))

    # ── Pedestrian at red light (2): static GPS, bus moves ───────────────
    for uid in ["pedestrian-A", "pedestrian-B"]:
        for i in range(10):
            pings.append(make_ping(uid, -70 + random.randint(-3, 3), 12.9716, 77.5946, 110 - i * 11))

    # ── Drive-by (1 ping only): fails Stage 1 ────────────────────────────
    pings.append(make_ping("drive-by-X", -80, 12.971, 77.594, 30))

    # ── RSSI-drop user (1): boarded then got off ──────────────────────────
    pings.extend([
        make_ping("left-bus-Y", -62, 12.9718, 77.595,  100),
        make_ping("left-bus-Y", -63, 12.9720, 77.595,  89),
        make_ping("left-bus-Y", -88, 12.9720, 77.595,  59),  # dropped off
        make_ping("left-bus-Y", -91, 12.9720, 77.595,  48),
    ])

    result = estimate_crowdedness(pings, BUS_UUID, reference_time=NOW)
    print(json.dumps(result, indent=2))
