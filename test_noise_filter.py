"""
test_noise_filter.py
====================
Pytest test suite for noise_filter.py.

Each test class focuses on one failure mode or feature.
Synthetic data is carefully constructed so the expected outcome is unambiguous.

Run:
    pytest test_noise_filter.py -v
    pytest test_noise_filter.py -v --tb=short   # compact tracebacks
"""

import math
import random
from datetime import datetime, timedelta, timezone

import pytest

from noise_filter import (
    FilterConfig,
    PingRecord,
    _centroid,
    _detect_rssi_drop,
    _estimate_bus_displacement,
    _median_smooth,
    _user_gps_displacement,
    estimate_crowdedness,
    filter_pings,
    haversine_distance,
    pings_from_store,
)

# ─────────────────────────────────────────────────────────────────────────────
# Shared fixtures & helpers
# ─────────────────────────────────────────────────────────────────────────────

BUS_UUID = "12345678-1234-5678-1234-56789abc0042"
OTHER_UUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

# A fixed "now" so all window calculations are deterministic
NOW = datetime(2026, 8, 28, 9, 0, 0, tzinfo=timezone.utc)


def ping(
    user: str,
    rssi: int,
    lat: float,
    lon: float,
    offset_secs: int = 60,
    uuid: str = BUS_UUID,
) -> PingRecord:
    """Factory: create one PingRecord with a timestamp relative to NOW."""
    return PingRecord(
        user_id=user,
        beacon_uuid=uuid,
        latitude=lat,
        longitude=lon,
        rssi_strength=rssi,
        timestamp=NOW - timedelta(seconds=offset_secs),
    )


def make_passenger_pings(
    user: str,
    n: int = 8,
    rssi_base: int = -65,
    rssi_jitter: int = 4,
    start_lat: float = 12.9716,
    start_lon: float = 77.5946,
    move_per_ping_m: float = 8.0,  # bus moves ~8 m per ping
    uuid: str = BUS_UUID,
) -> list[PingRecord]:
    """
    Build a realistic passenger sequence: slightly varying RSSI + moving GPS
    matching the bus's movement.
    Pings are 10 seconds apart, newest first.
    """
    pings = []
    for i in range(n):
        # Move approximately north (0.000009° ≈ 1 m latitude)
        lat = start_lat + (n - 1 - i) * move_per_ping_m * 9e-6
        rssi = rssi_base + random.randint(-rssi_jitter, rssi_jitter)
        pings.append(ping(user, rssi, lat, start_lon, offset_secs=i * 10, uuid=uuid))
    return pings


def make_pedestrian_pings(
    user: str,
    n: int = 8,
    rssi_base: int = -70,
    rssi_jitter: int = 4,
    fixed_lat: float = 12.9716,
    fixed_lon: float = 77.5946,
    uuid: str = BUS_UUID,
) -> list[PingRecord]:
    """
    Build a pedestrian sequence: static GPS + slightly varying RSSI.
    GPS doesn't move because the user is standing at a bus stop / red light.
    """
    return [
        ping(user, rssi_base + random.randint(-rssi_jitter, rssi_jitter),
             fixed_lat, fixed_lon, offset_secs=i * 10, uuid=uuid)
        for i in range(n)
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Unit tests — geometry helpers
# ─────────────────────────────────────────────────────────────────────────────

class TestHaversine:
    def test_same_point_is_zero(self):
        assert haversine_distance(12.97, 77.59, 12.97, 77.59) == pytest.approx(0.0)

    def test_known_distance_london_paris(self):
        # London (51.5074, -0.1278) to Paris (48.8566, 2.3522).
        # Haversine spherical approximation gives ~343,556 m.
        # (True geodesic is ~341,550 m; ~0.5% error is expected for spherical Earth.)
        d = haversine_distance(51.5074, -0.1278, 48.8566, 2.3522)
        assert 340_000 < d < 346_000, f"Got {d:.0f} m"

    def test_100m_north(self):
        # ~0.0009° latitude ≈ 100 m
        d = haversine_distance(12.9716, 77.5946, 12.9725, 77.5946)
        assert 95 < d < 105, f"Expected ~100 m, got {d:.1f} m"

    def test_symmetry(self):
        a = haversine_distance(12.97, 77.59, 12.98, 77.60)
        b = haversine_distance(12.98, 77.60, 12.97, 77.59)
        assert a == pytest.approx(b)


class TestCentroid:
    def test_two_equal_points(self):
        p1 = ping("u1", -60, 12.0, 77.0)
        p2 = ping("u2", -60, 12.0, 77.0)
        lat, lon = _centroid([p1, p2])
        assert lat == pytest.approx(12.0)
        assert lon == pytest.approx(77.0)

    def test_midpoint(self):
        p1 = ping("u1", -60, 10.0, 20.0)
        p2 = ping("u2", -60, 20.0, 40.0)
        lat, lon = _centroid([p1, p2])
        assert lat == pytest.approx(15.0)
        assert lon == pytest.approx(30.0)


# ─────────────────────────────────────────────────────────────────────────────
# Unit tests — signal processing helpers
# ─────────────────────────────────────────────────────────────────────────────

class TestMedianSmooth:
    def test_removes_spike(self):
        raw = [-60, -61, -95, -62, -60]  # -95 is a spike
        smoothed = _median_smooth(raw, window=3)
        # Middle value should be pulled toward neighbours
        assert smoothed[2] > -80, f"Spike not removed: {smoothed[2]}"

    def test_preserves_dc(self):
        raw = [-65] * 10
        smoothed = _median_smooth(raw, window=5)
        assert all(abs(v - -65) < 0.01 for v in smoothed)

    def test_output_length_matches_input(self):
        raw = list(range(-80, -70))
        assert len(_median_smooth(raw, window=3)) == len(raw)

    def test_single_element(self):
        assert _median_smooth([-70], window=1) == [-70]


class TestRssiDropDetector:
    def _pings_with_rssi(self, rssil: list[int]) -> list[PingRecord]:
        return [
            ping("u", r, 12.97, 77.59, offset_secs=i * 10)
            for i, r in enumerate(rssil)
        ]

    def test_no_drop_returns_none(self):
        pings_list = self._pings_with_rssi([-65, -66, -64, -67, -65])
        smoothed = [float(r) for r in [-65, -66, -64, -67, -65]]
        result = _detect_rssi_drop(pings_list, smoothed, drop_threshold=20, window_secs=30)
        assert result is None

    def test_sudden_drop_detected(self):
        # Oldest ping first (lowest offset_secs = most recent = wrong order).
        # _pings_with_rssi assigns offset_secs=i*10, so index 0 → offset=0 (newest).
        # The detector sorts pings by timestamp so we must ensure the drop
        # goes from strong→weak as time progresses (older → newer).
        # offset_secs counts back from NOW: offset=30 is older, offset=0 is newer.
        # So to produce a drop (strong early, weak later) we need:
        #   early ping (high offset_secs) = strong RSSI
        #   late ping  (low  offset_secs) = weak RSSI
        pings_list = [
            ping("u", -60, 12.97, 77.59, offset_secs=30),   # older, strong
            ping("u", -61, 12.97, 77.59, offset_secs=20),
            ping("u", -85, 12.97, 77.59, offset_secs=10),   # newer, weak (25 dBm drop)
            ping("u", -88, 12.97, 77.59, offset_secs=0),
        ]
        # Sort ascending by timestamp before passing (as filter_pings does internally)
        pings_list_sorted = sorted(pings_list, key=lambda p: p.timestamp)
        smoothed = [float(p.rssi_strength) for p in pings_list_sorted]
        result = _detect_rssi_drop(pings_list_sorted, smoothed, drop_threshold=20, window_secs=30)
        assert result is not None, "25 dBm drop in 10s should be detected"
        assert "dropped" in result.lower()

    def test_slow_drop_not_flagged(self):
        # Drop happens over 60 s (outside window_secs=30)
        pings_list = [
            ping("u", -60, 12.97, 77.59, offset_secs=0),
            ping("u", -82, 12.97, 77.59, offset_secs=60),  # 60 s gap
        ]
        pings_list = sorted(pings_list, key=lambda p: p.timestamp)
        smoothed = [-60.0, -82.0]
        result = _detect_rssi_drop(pings_list, smoothed, drop_threshold=20, window_secs=30)
        assert result is None, f"Slow drop should not be flagged: {result}"


class TestBusDisplacement:
    def test_stationary_bus_returns_near_zero(self):
        # All pings at the same location
        all_pings = [ping(f"u{i}", -65, 12.97, 77.59, offset_secs=i * 5)
                     for i in range(10)]
        d = _estimate_bus_displacement(all_pings)
        assert d < 5.0, f"Stationary bus displaced {d:.1f} m"

    def test_moving_bus_detected(self):
        # 10 pings, bus moves ~80 m north over the sequence
        pings_list = []
        for i in range(10):
            lat = 12.9716 + i * 0.000072  # ~8 m per step
            pings_list.append(ping("u1", -65, lat, 77.5946, offset_secs=i * 10))
        d = _estimate_bus_displacement(pings_list)
        assert d > 30.0, f"Moving bus not detected: {d:.1f} m"

    def test_too_few_pings_returns_zero(self):
        pings_list = [ping("u1", -65, 12.97, 77.59)]
        assert _estimate_bus_displacement(pings_list) == 0.0


# ─────────────────────────────────────────────────────────────────────────────
# Integration tests — filter_pings()
# ─────────────────────────────────────────────────────────────────────────────

class TestFilterPings:
    """End-to-end filter pipeline tests with labelled synthetic scenarios."""

    def _run(self, pings: list[PingRecord], **cfg_kwargs) -> object:
        cfg = FilterConfig(**cfg_kwargs) if cfg_kwargs else None
        return filter_pings(pings, BUS_UUID, config=cfg, reference_time=NOW)

    # ── Stage 1 ───────────────────────────────────────────────────────────

    def test_stage1_single_ping_rejected(self):
        """One ping = drive-by detection; must be rejected."""
        pings = [ping("drive-by", -70, 12.97, 77.59, offset_secs=30)]
        r = self._run(pings)
        assert "drive-by" not in r.valid_user_ids
        assert any("Stage 1" in (x.rejection_stage or "") for x in r.rejections)

    def test_stage1_two_pings_rejected_by_default(self):
        """Default min_pings=3; two pings should fail."""
        pings = [ping("u", -65, 12.97, 77.59, offset_secs=i * 10) for i in range(2)]
        r = self._run(pings)
        assert "u" not in r.valid_user_ids

    def test_stage1_custom_min_pings(self):
        """With min_pings=2, two pings should pass."""
        pings = [ping("u", -65, 12.97, 77.59, offset_secs=i * 10) for i in range(2)]
        r = self._run(pings, min_pings=2, max_rssi_std_dev=999)
        assert "u" in r.valid_user_ids

    # ── Stage 3 ───────────────────────────────────────────────────────────

    def test_stage3_rssi_drop_user_rejected(self):
        """User whose RSSI drops sharply should be removed (they left the bus)."""
        drop_pings = [
            ping("drop-user", -62, 12.9716, 77.5946, offset_secs=90),
            ping("drop-user", -63, 12.9720, 77.5946, offset_secs=80),
            ping("drop-user", -64, 12.9724, 77.5946, offset_secs=70),
            # Sharp drop: -64 → -88 in ~10 s (24 dBm, within window_secs)
            ping("drop-user", -88, 12.9724, 77.5946, offset_secs=60),
            ping("drop-user", -91, 12.9724, 77.5946, offset_secs=50),
        ]
        r = self._run(drop_pings)
        assert "drop-user" not in r.valid_user_ids
        stage3 = [x for x in r.rejections if x.rejection_stage == "Stage 3 — RSSI drop"]
        assert len(stage3) == 1

    # ── Stage 4 ───────────────────────────────────────────────────────────

    def test_stage4_unstable_rssi_rejected(self):
        """
        Highly variable RSSI indicates intermittent contact — pedestrian
        walking in and out of BLE range.

        We set median_window_size=1 to bypass smoothing and test Stage 4
        in isolation. The raw RSSI std dev (~10 dBm) exceeds max_rssi_std_dev=8.
        """
        # Pattern std dev ≈ 10 dBm (oscillates between -58 and -78)
        rssil = [-58, -78, -60, -76, -59, -77, -61, -75]
        noisy_pings = [
            ping("noisy-pedestrian", r, 12.9716, 77.5946, offset_secs=i * 10)
            for i, r in enumerate(rssil)
        ]
        # median_window_size=1 = no smoothing → raw std dev hits Stage 4
        r = self._run(noisy_pings, max_rssi_std_dev=8.0,
                      median_window_size=1, bus_movement_threshold_m=999)
        assert "noisy-pedestrian" not in r.valid_user_ids
        stage4 = [x for x in r.rejections if x.rejection_stage == "Stage 4 — RSSI instability"]
        assert len(stage4) == 1, f"Expected Stage 4 rejection, got: {r.rejections}"


    def test_stage4_stable_rssi_passes(self):
        """A true passenger has a stable, consistent RSSI."""
        stable_pings = [
            ping("stable-passenger", -65 + (i % 3 - 1), 12.9716 + i * 8e-6, 77.5946,
                 offset_secs=i * 10)
            for i in range(8)
        ]
        # Bus must also appear stationary (or moved) — use low bus_movement_threshold
        r = self._run(stable_pings, bus_movement_threshold_m=999)
        assert "stable-passenger" in r.valid_user_ids

    # ── Stage 5 ───────────────────────────────────────────────────────────

    def test_stage5_static_pedestrian_rejected(self):
        """
        Pedestrian at red light: GPS doesn't move, but the bus (collective
        centroid of other users) moves significantly.
        """
        # Passengers moving with the bus
        passenger_pings: list[PingRecord] = []
        for uid in [f"p{i}" for i in range(4)]:
            passenger_pings.extend(make_passenger_pings(uid, n=8, move_per_ping_m=8))

        # Pedestrian with completely static GPS
        ped_pings = make_pedestrian_pings("static-ped", n=8)

        all_pings = passenger_pings + ped_pings
        r = filter_pings(all_pings, BUS_UUID,
                         config=FilterConfig(bus_movement_threshold_m=20,
                                             user_static_threshold_m=8,
                                             max_rssi_std_dev=15),
                         reference_time=NOW)

        assert "static-ped" not in r.valid_user_ids
        stage5 = [x for x in r.rejections if x.rejection_stage == "Stage 5 — GPS drift"]
        assert len(stage5) >= 1

    def test_stage5_not_applied_when_bus_stationary(self):
        """
        If the bus itself isn't moving (e.g., at a terminal), Stage 5 must
        NOT reject static users — they could be genuine passengers.
        """
        # Stationary bus scenario — all users at same location
        static_pings = [
            ping("user-stationary", -65, 12.9716, 77.5946, offset_secs=i * 10)
            for i in range(8)
        ]
        r = filter_pings(
            static_pings, BUS_UUID,
            config=FilterConfig(bus_movement_threshold_m=25, max_rssi_std_dev=999),
            reference_time=NOW,
        )
        # Bus displacement < 25 m → Stage 5 should not trigger
        assert "user-stationary" in r.valid_user_ids

    # ── Window clipping ────────────────────────────────────────────────────

    def test_out_of_window_pings_ignored(self):
        """Pings older than window_minutes=2 must be discarded."""
        old_pings = [
            ping("old-user", -65, 12.97, 77.59, offset_secs=200),  # 200 s > 120 s
            ping("old-user", -65, 12.97, 77.59, offset_secs=210),
            ping("old-user", -65, 12.97, 77.59, offset_secs=220),
        ]
        r = filter_pings(old_pings, BUS_UUID,
                         config=FilterConfig(window_minutes=2),
                         reference_time=NOW)
        assert "old-user" not in r.valid_user_ids
        assert r.total_users_seen == 0   # no users in window at all

    def test_different_beacon_pings_ignored(self):
        """Pings for a different bus must not contaminate this bus's results."""
        wrong_uuid_pings = make_passenger_pings("user-on-other-bus", uuid=OTHER_UUID)
        r = filter_pings(wrong_uuid_pings, BUS_UUID, reference_time=NOW)
        assert r.total_users_seen == 0

    # ── Happy path ────────────────────────────────────────────────────────

    def test_genuine_passengers_all_pass(self):
        """5 real passengers with well-behaved data should all be accepted."""
        pings: list[PingRecord] = []
        for i in range(5):
            pings.extend(make_passenger_pings(f"passenger-{i}", n=8,
                                              start_lat=12.9716 + i * 0.001))
        r = filter_pings(pings, BUS_UUID,
                         config=FilterConfig(bus_movement_threshold_m=999),
                         reference_time=NOW)
        assert set(r.valid_user_ids) == {f"passenger-{i}" for i in range(5)}

    def test_mixed_population(self):
        """
        Realistic scenario: 6 passengers + 3 pedestrians + 1 drive-by.
        Should accept exactly the 6 passengers.
        """
        pings: list[PingRecord] = []

        # Genuine passengers — moving with bus
        for i in range(6):
            pings.extend(make_passenger_pings(f"pass-{i}", n=8, move_per_ping_m=8))

        # Pedestrians — static GPS (bus moves >25 m)
        for i in range(3):
            pings.extend(make_pedestrian_pings(f"ped-{i}", n=8))

        # Drive-by — single ping
        pings.append(ping("drive-by", -75, 12.9716, 77.5946, offset_secs=50))

        r = filter_pings(
            pings, BUS_UUID,
            config=FilterConfig(
                bus_movement_threshold_m=20,
                user_static_threshold_m=8,
                max_rssi_std_dev=15,
                min_pings=3,
            ),
            reference_time=NOW,
        )

        valid = set(r.valid_user_ids)
        expected_valid = {f"pass-{i}" for i in range(6)}
        expected_rejected = {f"ped-{i}" for i in range(3)} | {"drive-by"}

        assert valid == expected_valid, f"Valid mismatch: {valid}"
        assert not expected_rejected.intersection(valid), "Some noise slipped through"


# ─────────────────────────────────────────────────────────────────────────────
# estimate_crowdedness() tests
# ─────────────────────────────────────────────────────────────────────────────

class TestEstimateCrowdedness:
    def _make_passengers(self, n: int) -> list[PingRecord]:
        pings = []
        for i in range(n):
            pings.extend(make_passenger_pings(f"user-{i}", n=6))
        return pings

    def test_returns_dict_with_required_keys(self):
        result = estimate_crowdedness([], BUS_UUID, reference_time=NOW)
        assert "beacon_uuid" in result
        assert "passenger_count" in result
        assert "level" in result
        assert "window_minutes" in result
        assert "analysis" in result

    def test_empty_returns_light(self):
        result = estimate_crowdedness([], BUS_UUID, reference_time=NOW)
        assert result["passenger_count"] == 0
        assert result["level"] == "Light"

    def test_light_level(self):
        pings = self._make_passengers(5)
        result = estimate_crowdedness(pings, BUS_UUID,
                                      config=FilterConfig(bus_movement_threshold_m=999),
                                      reference_time=NOW)
        assert 0 <= result["passenger_count"] <= 10
        assert result["level"] == "Light"

    def test_moderate_level(self):
        pings = self._make_passengers(20)
        result = estimate_crowdedness(pings, BUS_UUID,
                                      config=FilterConfig(bus_movement_threshold_m=999),
                                      reference_time=NOW)
        assert 11 <= result["passenger_count"] <= 30
        assert result["level"] == "Moderate"

    def test_full_level(self):
        pings = self._make_passengers(35)
        result = estimate_crowdedness(pings, BUS_UUID,
                                      config=FilterConfig(bus_movement_threshold_m=999),
                                      reference_time=NOW)
        assert result["passenger_count"] >= 31
        assert result["level"] == "Full"

    def test_beacon_uuid_normalised_to_lowercase(self):
        result = estimate_crowdedness([], BUS_UUID.upper(), reference_time=NOW)
        assert result["beacon_uuid"] == BUS_UUID.lower()

    def test_analysis_rejection_breakdown_populated(self):
        # 5 passengers + 1 drive-by
        pings = self._make_passengers(5)
        pings.append(ping("drive-by", -75, 12.97, 77.59, offset_secs=30))
        result = estimate_crowdedness(pings, BUS_UUID,
                                      config=FilterConfig(bus_movement_threshold_m=999),
                                      reference_time=NOW)
        assert result["analysis"]["rejected_devices"] >= 1
        assert "Stage 1 — Min pings" in result["analysis"]["rejection_breakdown"]

    def test_json_serialisable(self):
        """Result must be JSON-serialisable without a custom encoder."""
        import json
        pings = self._make_passengers(3)
        result = estimate_crowdedness(pings, BUS_UUID,
                                      config=FilterConfig(bus_movement_threshold_m=999),
                                      reference_time=NOW)
        serialised = json.dumps(result)
        parsed = json.loads(serialised)
        assert parsed["level"] in ("Light", "Moderate", "Full")

    def test_window_minutes_respected(self):
        """
        Pings inside 1-minute window should count;
        pings from 90 seconds ago should not.
        """
        recent = [ping("recent-user", -65, 12.97, 77.59, offset_secs=i * 5)
                  for i in range(6)]
        old = [ping("old-user", -65, 12.97, 77.59, offset_secs=90 + i * 5)
               for i in range(6)]
        all_pings = recent + old

        result = estimate_crowdedness(
            all_pings, BUS_UUID,
            config=FilterConfig(window_minutes=1, bus_movement_threshold_m=999),
            reference_time=NOW,
        )
        assert result["passenger_count"] == 1   # only recent-user passes


# ─────────────────────────────────────────────────────────────────────────────
# pings_from_store() adapter tests
# ─────────────────────────────────────────────────────────────────────────────

class TestPingsFromStore:
    def test_converts_string_timestamp(self):
        raw = [{
            "user_id": "u1",
            "beacon_uuid": BUS_UUID,
            "latitude": 12.97,
            "longitude": 77.59,
            "rssi_strength": -65,
            "timestamp": "2026-08-28T09:00:00+00:00",
        }]
        records = pings_from_store(raw)
        assert len(records) == 1
        assert isinstance(records[0].timestamp, datetime)

    def test_converts_datetime_timestamp(self):
        raw = [{
            "user_id": "u1",
            "beacon_uuid": BUS_UUID,
            "latitude": 12.97,
            "longitude": 77.59,
            "rssi_strength": -65,
            "timestamp": datetime(2026, 8, 28, 9, tzinfo=timezone.utc),
        }]
        records = pings_from_store(raw)
        assert records[0].timestamp.tzinfo is not None

    def test_invalid_rssi_raises(self):
        raw = [{
            "user_id": "u1",
            "beacon_uuid": BUS_UUID,
            "latitude": 12.97,
            "longitude": 77.59,
            "rssi_strength": 5,   # positive RSSI — invalid
            "timestamp": NOW,
        }]
        with pytest.raises(ValueError):
            pings_from_store(raw)


# ─────────────────────────────────────────────────────────────────────────────
# Edge case & boundary tests
# ─────────────────────────────────────────────────────────────────────────────

class TestEdgeCases:
    def test_single_user_single_ping_rejected(self):
        pings = [ping("solo", -65, 12.97, 77.59)]
        r = filter_pings(pings, BUS_UUID, reference_time=NOW)
        assert r.valid_user_ids == []

    def test_exactly_min_pings_passes(self):
        """User with exactly min_pings pings should not be rejected by Stage 1."""
        n = 3
        pings = [ping("exact", -65, 12.97 + i * 8e-6, 77.59, offset_secs=i * 10)
                 for i in range(n)]
        r = filter_pings(pings, BUS_UUID,
                         config=FilterConfig(min_pings=n, bus_movement_threshold_m=999,
                                             max_rssi_std_dev=999),
                         reference_time=NOW)
        assert "exact" in r.valid_user_ids

    def test_very_high_rssi_std_rejected(self):
        # Alternating extreme values → enormous std dev
        rssil = [-40, -99, -40, -99, -40, -99]
        noisy = [ping("noisy", r, 12.97, 77.59, offset_secs=i * 10)
                 for i, r in enumerate(rssil)]
        r = filter_pings(noisy, BUS_UUID,
                         config=FilterConfig(max_rssi_std_dev=12.0, bus_movement_threshold_m=999),
                         reference_time=NOW)
        assert "noisy" not in r.valid_user_ids

    def test_duplicate_user_id_counted_once(self):
        """Same user_id pinging many times = 1 passenger, not many."""
        pings = make_passenger_pings("repeat-user", n=20)
        result = estimate_crowdedness(pings, BUS_UUID,
                                      config=FilterConfig(bus_movement_threshold_m=999),
                                      reference_time=NOW)
        assert result["passenger_count"] == 1
