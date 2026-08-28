/// app_config.dart
/// ----------------
/// Single source of truth for all configurable constants.
/// Change these values here and they propagate everywhere in the app.
library;

class AppConfig {
  AppConfig._(); // prevent instantiation

  // ── BLE ──────────────────────────────────────────────────────────────────

  /// Service UUID broadcast by the BLE beacon installed on the bus.
  /// Must match the UUID in ble_beacon.py / soft_beacon.py.
  static const String targetBusUuid =
      '12345678-1234-5678-1234-56789abc0042';

  /// RSSI threshold in dBm.
  /// Readings stronger (closer to 0) than this value mean the user is
  /// very likely aboard the bus (within ~2–3 metres of the beacon).
  /// Readings weaker than this are ignored to reduce false positives.
  static const int rssiThresholdDbm = -75;

  /// How long (seconds) a single BLE scan window lasts before restarting.
  /// Shorter = more responsive; longer = more battery friendly.
  static const int scanWindowSeconds = 10;

  // ── Periodic Upload ──────────────────────────────────────────────────────

  /// How often the app POSTs location data to the backend (seconds).
  static const int uploadIntervalSeconds = 10;

  // ── Backend API ──────────────────────────────────────────────────────────

  /// Base URL of the FastAPI transit tracker backend.
  /// Change to your server's LAN IP or domain for real devices.
  static const String apiBaseUrl = 'http://10.0.2.2:8000'; // Android emulator
  // static const String apiBaseUrl = 'http://localhost:8000'; // iOS simulator
  // static const String apiBaseUrl = 'http://192.168.1.x:8000'; // real device

  static const String locationEndpoint = '$apiBaseUrl/api/location';

  // ── Foreground Service Notification (Android) ────────────────────────────

  static const String notificationChannelId = 'transit_tracker_fg';
  static const String notificationChannelName = 'Transit Tracker';
  static const int foregroundNotificationId = 888;

  // ── GPS ──────────────────────────────────────────────────────────────────

  /// Desired accuracy for GPS fixes during active tracking.
  /// LocationAccuracy.high uses GPS + network; reduces to 'medium' to save battery.
  static const double locationTimeoutSeconds = 10.0;
}
