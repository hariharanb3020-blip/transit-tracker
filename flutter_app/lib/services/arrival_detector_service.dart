/// arrival_detector_service.dart
/// --------------------------------
/// Monitors BLE scan results for TWO simultaneous beacon signals and fires
/// a bus arrival event when both are strong enough simultaneously.
///
/// DETECTION LOGIC
/// ───────────────
///  ┌──────────────────────────┐     ┌───────────────────────────────┐
///  │  Bus STOP beacon         │ AND │  Approaching BUS beacon        │
///  │  (fixed UUID at the stop)│     │  (UUID from BLE beacon / soft  │
///  │  RSSI ≥ -80 dBm          │     │   beacon, RSSI ≥ -75 dBm)     │
///  └──────────────────────────┘     └───────────────────────────────┘
///                    │                             │
///                    └──────────────┬──────────────┘
///                                   ▼
///               Both detected within DETECTION_WINDOW_SECONDS?
///                                   │
///                          YES      │
///                          ────────►│──► GET /api/bus/{uuid}/status
///                                   │       (fetch crowdedness level)
///                                   ▼
///                        BusArrival event emitted
///                                   │
///                          ────────►│──► TtsService.announceArrival()
///
/// WHY TWO BEACONS?
/// ────────────────
/// The bus beacon alone can be picked up blocks away at a red light.
/// Requiring the bus STOP beacon ensures the user is physically at the
/// correct stop — not just on the same street. This dramatically reduces
/// false positives.
library;

import 'dart:async';
import 'dart:convert';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';
import 'package:http/http.dart' as http;

import '../config/app_config.dart';
import '../models/bus_arrival.dart';
import 'tts_service.dart';

// ── Bus stop configuration ────────────────────────────────────────────────────

/// Bus routes map: beacon UUID → {lineName, destination}.
/// In a real deployment, this would be fetched from the backend API at startup
/// so new routes don't require an app update.
const Map<String, Map<String, String>> kBusRouteInfo = {
  '12345678-1234-5678-1234-56789abc0042': {
    'lineName': '42',
    'destination': 'Central Station',
  },
  '12345678-1234-5678-1234-56789abc0007': {
    'lineName': '7',
    'destination': 'Airport Terminal 2',
  },
  '12345678-1234-5678-1234-56789abc0099': {
    'lineName': '99',
    'destination': 'University Campus',
  },
};

// ── Service ───────────────────────────────────────────────────────────────────

class ArrivalDetectorService {
  final TtsService _ttsService;
  final http.Client _httpClient;

  ArrivalDetectorService({
    required TtsService ttsService,
    http.Client? httpClient,
  })  : _ttsService = ttsService,
        _httpClient = httpClient ?? http.Client();

  // ── BLE scan state ────────────────────────────────────────────────────────

  /// UUIDs and RSSI of both beacon types currently in range.
  /// Updated every time a new scan result arrives.
  final Map<String, int> _detectedBuses = {};    // busUuid → rssi
  DateTime? _busStopLastSeen;
  bool _busStopInRange = false;

  /// UUID of the bus stop beacon at the user's current stop.
  /// This MUST be set before calling [start] — obtained from QR code, NFC,
  /// or a backend look-up based on GPS coordinates.
  String? busStopUuid;

  // ── Detection parameters ──────────────────────────────────────────────────

  /// Bus stop beacon: only needs to be seen once to count as "at stop".
  static const int _busStopRssiThreshold = -80; // dBm, wider because it's fixed
  static const int _busBeaconRssiThreshold = -72; // dBm, stricter for bus approach

  /// If the bus stop beacon hasn't been seen for this long, clear the flag.
  static const int _busStopTimeoutSeconds = 20;

  /// How often to re-evaluate the detection state.
  static const int _detectionLoopIntervalMs = 1000;

  // ── Streams & subscriptions ───────────────────────────────────────────────
  StreamSubscription<List<ScanResult>>? _scanSub;
  Timer? _detectionLoopTimer;
  Timer? _scanRestartTimer;
  bool _running = false;

  /// Fired when a confirmed bus arrival is detected and announced.
  final _arrivalController = StreamController<BusArrival>.broadcast();
  Stream<BusArrival> get arrivalEvents => _arrivalController.stream;

  // ── Lifecycle ─────────────────────────────────────────────────────────────

  /// Start scanning. Set [busStopUuid] before calling this.
  Future<void> start() async {
    if (_running) return;
    _running = true;

    await _ttsService.announceStatus('Accessibility mode active. Scanning for your bus.');
    await _startScanWindow();

    // Periodic evaluation loop: checks if stop + bus are simultaneously in range
    _detectionLoopTimer = Timer.periodic(
      const Duration(milliseconds: _detectionLoopIntervalMs),
      (_) => _evaluateDetection(),
    );
  }

  Future<void> stop() async {
    _running = false;
    _detectionLoopTimer?.cancel();
    _scanRestartTimer?.cancel();
    await _scanSub?.cancel();
    if (await FlutterBluePlus.isScanning.first) {
      await FlutterBluePlus.stopScan();
    }
    await _ttsService.announceStatus('Accessibility scanning stopped.');
  }

  void dispose() {
    _arrivalController.close();
    _ttsService.dispose();
    _httpClient.close();
  }

  // ── BLE scan loop ─────────────────────────────────────────────────────────

  Future<void> _startScanWindow() async {
    if (!_running) return;
    await _scanSub?.cancel();

    try {
      // Scan for ALL service UUIDs — we need to catch both bus stop + bus beacons.
      // We combine both in one scan rather than two separate scans to minimise
      // radio on-time and battery drain.
      final uuids = <Guid>[];

      // Add the bus stop UUID if configured
      if (busStopUuid != null) uuids.add(Guid(busStopUuid!));

      // Add all known bus UUIDs
      for (final uuid in kBusRouteInfo.keys) {
        uuids.add(Guid(uuid));
      }

      await FlutterBluePlus.startScan(
        withServices: uuids,
        timeout: Duration(seconds: AppConfig.scanWindowSeconds),
        androidUsesFineLocation: true,
      );
    } catch (e) {
      // ignore: avoid_print
      print('[ArrivalDetector] Scan start error: $e');
      if (_running) {
        _scanRestartTimer = Timer(const Duration(seconds: 5), _startScanWindow);
      }
      return;
    }

    _scanSub = FlutterBluePlus.scanResults.listen(_onScanResults);

    // Restart scan window when it times out
    _isScanningSub?.cancel();
    _isScanningSub = FlutterBluePlus.isScanning.listen((scanning) {
      if (!scanning && _running) {
        _scanRestartTimer?.cancel();
        _scanRestartTimer =
            Timer(const Duration(seconds: 2), _startScanWindow);
      }
    });
  }

  StreamSubscription<bool>? _isScanningSub;

  // ── Scan result processing ────────────────────────────────────────────────

  void _onScanResults(List<ScanResult> results) {
    final now = DateTime.now();

    for (final result in results) {
      final advertisedUuids = result.advertisementData.serviceUuids
          .map((g) => g.toString().toLowerCase())
          .toSet();

      // ── Bus stop beacon check ───────────────────────────────────────────
      if (busStopUuid != null &&
          advertisedUuids.contains(busStopUuid!.toLowerCase()) &&
          result.rssi >= _busStopRssiThreshold) {
        _busStopInRange = true;
        _busStopLastSeen = now;
      }

      // ── Bus beacon check ────────────────────────────────────────────────
      for (final busUuid in kBusRouteInfo.keys) {
        if (advertisedUuids.contains(busUuid.toLowerCase()) &&
            result.rssi >= _busBeaconRssiThreshold) {
          _detectedBuses[busUuid] = result.rssi;
        }
      }
    }
  }

  // ── Detection evaluation ──────────────────────────────────────────────────

  /// Called every [_detectionLoopIntervalMs] ms.
  /// Checks if a bus stop + bus are simultaneously in range and triggers
  /// the announcement if so.
  Future<void> _evaluateDetection() async {
    // Age-out the bus stop signal if not seen recently
    if (_busStopLastSeen != null) {
      final staleSecs =
          DateTime.now().difference(_busStopLastSeen!).inSeconds;
      if (staleSecs > _busStopTimeoutSeconds) {
        _busStopInRange = false;
        _busStopLastSeen = null;
      }
    }

    if (!_busStopInRange) return;         // Not at a bus stop
    if (_detectedBuses.isEmpty) return;   // No bus approaching

    // ── Dual beacon condition met! ────────────────────────────────────────
    // Process each approaching bus (there could be multiple routes)
    for (final entry in _detectedBuses.entries) {
      final busUuid = entry.key;
      final rssi = entry.value;
      await _handleArrival(busUuid: busUuid, rssi: rssi);
    }

    // Clear detected buses after processing so we don't fire repeatedly
    // (cooldown in TtsService handles the re-announcement window)
    _detectedBuses.clear();
  }

  // ── Arrival handler ───────────────────────────────────────────────────────

  /// Fetches crowdedness from the backend, builds a [BusArrival], and
  /// fires the TTS announcement.
  Future<void> _handleArrival({
    required String busUuid,
    required int rssi,
  }) async {
    final routeInfo = kBusRouteInfo[busUuid];
    if (routeInfo == null) return;

    // Step 1: Fetch crowdedness level from the FastAPI backend
    final crowdedness = await _fetchCrowdedness(busUuid);

    // Step 2: Build the arrival model
    final arrival = BusArrival(
      lineName: routeInfo['lineName']!,
      destination: routeInfo['destination']!,
      crowdedness: crowdedness,
      busBeaconUuid: busUuid,
      busStopBeaconUuid: busStopUuid ?? '',
      busRssi: rssi,
      detectedAt: DateTime.now(),
    );

    // ignore: avoid_print
    print('[ArrivalDetector] Triggering announcement: $arrival');

    // Step 3: Speak the announcement
    // announceArrival() handles cooldown deduplication internally.
    await _ttsService.announceArrival(
      arrival.announcementText,
      busUuid: busUuid,
    );

    // Step 4: Emit the event to the UI
    _arrivalController.add(arrival);
  }

  // ── Backend call ──────────────────────────────────────────────────────────

  /// GET /api/bus/{uuid}/status and parse the crowdedness level.
  /// Falls back to [CrowdednessLevel.light] on any error so the
  /// announcement is always spoken even if the network is down.
  Future<CrowdednessLevel> _fetchCrowdedness(String busUuid) async {
    try {
      final uri = Uri.parse('${AppConfig.apiBaseUrl}/api/bus/$busUuid/status');
      final response = await _httpClient.get(uri).timeout(
            const Duration(seconds: 4),
          );
      if (response.statusCode == 200) {
        final json = jsonDecode(response.body) as Map<String, dynamic>;
        final levelStr = json['level'] as String? ?? 'Light';
        return CrowdednessLevel.fromString(levelStr);
      }
    } catch (e) {
      // ignore: avoid_print
      print('[ArrivalDetector] Crowdedness fetch failed: $e — using default');
    }
    return CrowdednessLevel.light;
  }
}
