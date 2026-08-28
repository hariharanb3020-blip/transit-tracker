/// location_payload.dart
/// ----------------------
/// Dart mirror of the FastAPI `LocationPayload` Pydantic model.
/// Ensures the JSON we POST matches what the backend expects exactly.
library;

class LocationPayload {
  final String userId;
  final String beaconUuid;
  final double latitude;
  final double longitude;
  final int rssiStrength;
  final DateTime timestamp;

  const LocationPayload({
    required this.userId,
    required this.beaconUuid,
    required this.latitude,
    required this.longitude,
    required this.rssiStrength,
    required this.timestamp,
  });

  /// Serialises to the JSON shape the FastAPI backend expects.
  /// Field names match the snake_case Pydantic model fields.
  Map<String, dynamic> toJson() => {
        'user_id': userId,
        'beacon_uuid': beaconUuid,
        'latitude': latitude,
        'longitude': longitude,
        'rssi_strength': rssiStrength,
        // ISO-8601 with UTC suffix — matches Pydantic's datetime parsing.
        'timestamp': timestamp.toUtc().toIso8601String(),
      };

  @override
  String toString() =>
      'LocationPayload(user=$userId, beacon=$beaconUuid, '
      'lat=$latitude, lon=$longitude, rssi=${rssiStrength}dBm)';
}
