/// bus_arrival.dart
/// -----------------
/// Immutable model representing a bus arrival event detected by the
/// dual-beacon (bus stop + approaching bus) system.
///
/// Passed into TtsService.announceArrival() to generate the audio cue:
///   "Bus Line [name] heading to [destination] is arriving now.
///    Current capacity is [crowdednessLevel]."
library;

import 'package:flutter/foundation.dart';

/// Crowdedness levels must match the bands in noise_filter.py's
/// _CROWDEDNESS_BANDS so the frontend and backend stay in sync.
enum CrowdednessLevel {
  light('Light', 'Light — plenty of seats available'),
  moderate('Moderate', 'Moderate — some seats available'),
  full('Full', 'Full — standing room only');

  /// Backend string returned by estimate_crowdedness()
  final String backendLabel;

  /// Spoken phrase used in the TTS announcement
  final String spokenPhrase;

  const CrowdednessLevel(this.backendLabel, this.spokenPhrase);

  /// Parse backend JSON string (case-insensitive) into the enum.
  static CrowdednessLevel fromString(String s) {
    return CrowdednessLevel.values.firstWhere(
      (e) => e.backendLabel.toLowerCase() == s.toLowerCase(),
      orElse: () => CrowdednessLevel.light,
    );
  }
}

@immutable
class BusArrival {
  /// Human-readable bus line name, e.g. "42" or "Express 7".
  final String lineName;

  /// Final destination of this bus route, e.g. "Central Station".
  final String destination;

  /// Crowdedness level fetched from the FastAPI backend.
  final CrowdednessLevel crowdedness;

  /// UUID of the approaching bus beacon.
  final String busBeaconUuid;

  /// UUID of the bus stop beacon where the user is standing.
  final String busStopBeaconUuid;

  /// RSSI of the bus beacon at time of detection (dBm).
  final int busRssi;

  /// When the arrival event was created.
  final DateTime detectedAt;

  const BusArrival({
    required this.lineName,
    required this.destination,
    required this.crowdedness,
    required this.busBeaconUuid,
    required this.busStopBeaconUuid,
    required this.busRssi,
    required this.detectedAt,
  });

  /// Builds the full TTS announcement string.
  ///
  /// Follows a consistent, predictable structure so visually impaired users
  /// always know what information to expect and in what order:
  ///   1. Bus identity (line name + destination)
  ///   2. Status ("is arriving now")
  ///   3. Capacity (crowdedness level + extra context)
  String get announcementText =>
      'Bus Line $lineName heading to $destination is arriving now. '
      'Current capacity is ${crowdedness.spokenPhrase}.';

  @override
  String toString() =>
      'BusArrival(line=$lineName, dest=$destination, '
      'crowdedness=${crowdedness.backendLabel}, rssi=${busRssi}dBm)';

  BusArrival copyWith({CrowdednessLevel? crowdedness}) => BusArrival(
        lineName: lineName,
        destination: destination,
        crowdedness: crowdedness ?? this.crowdedness,
        busBeaconUuid: busBeaconUuid,
        busStopBeaconUuid: busStopBeaconUuid,
        busRssi: busRssi,
        detectedAt: detectedAt,
      );
}
