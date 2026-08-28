/// ble_scanner_service.dart
/// -------------------------
/// Wraps flutter_blue_plus to continuously scan for the target bus beacon.
///
/// Responsibilities:
///   - Start / stop BLE scans in a repeating loop (scan → pause → repeat)
///   - Emit BeaconEvent.detected when target UUID found with strong RSSI
///   - Emit BeaconEvent.lost when the beacon has not been seen for >15 s
///   - Surface scan state and latest RSSI to the UI via streams
library;

import 'dart:async';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';
import '../config/app_config.dart';

// ── Events ───────────────────────────────────────────────────────────────────

enum BeaconEventType { detected, lost }

class BeaconEvent {
  final BeaconEventType type;
  final int rssi;
  final String beaconUuid;
  final DateTime time;

  BeaconEvent({
    required this.type,
    required this.rssi,
    required this.beaconUuid,
    required this.time,
  });
}

// ── Service ───────────────────────────────────────────────────────────────────

class BleScannerService {
  // ── Public streams ────────────────────────────────────────────────────────

  /// Emits BeaconEvent.detected / lost as the bus comes in/out of range.
  Stream<BeaconEvent> get beaconEvents => _eventController.stream;

  /// Emits true while a BLE scan window is active.
  Stream<bool> get isScanning => FlutterBluePlus.isScanning;

  /// Latest RSSI reading for the target beacon, null if not in range.
  int? get latestRssi => _latestRssi;

  // ── Internal state ────────────────────────────────────────────────────────

  final _eventController = StreamController<BeaconEvent>.broadcast();

  StreamSubscription<List<ScanResult>>? _scanResultsSub;
  StreamSubscription<bool>? _isScanningSub;
  Timer? _scanRestartTimer;
  Timer? _lostTimer;       // fires if beacon not seen for _lostTimeoutSeconds

  int? _latestRssi;
  bool _beaconDetected = false;
  bool _running = false;

  static const int _lostTimeoutSeconds = 15;

  // ── Lifecycle ─────────────────────────────────────────────────────────────

  /// Call once to begin the scan loop.
  Future<void> start() async {
    if (_running) return;
    _running = true;
    await _startScanWindow();
  }

  /// Gracefully shut everything down.
  Future<void> stop() async {
    _running = false;
    _scanRestartTimer?.cancel();
    _lostTimer?.cancel();
    await _scanResultsSub?.cancel();
    await _isScanningSub?.cancel();

    if (await FlutterBluePlus.isScanning.first) {
      await FlutterBluePlus.stopScan();
    }
  }

  void dispose() {
    _eventController.close();
  }

  // ── Scan loop ─────────────────────────────────────────────────────────────

  Future<void> _startScanWindow() async {
    if (!_running) return;

    // Cancel any previous result subscription before restarting
    await _scanResultsSub?.cancel();

    try {
      // Start a scan window. withServices filters the OS-level scan to
      // only return packets advertising our bus service UUID — much more
      // battery efficient than scanning everything.
      await FlutterBluePlus.startScan(
        withServices: [Guid(AppConfig.targetBusUuid)],
        timeout: Duration(seconds: AppConfig.scanWindowSeconds),
        androidUsesFineLocation: true,
      );
    } on FlutterBluePlusException catch (e) {
      _handleBleError(e);
      return;
    }

    // Listen to scan results for this window
    _scanResultsSub = FlutterBluePlus.scanResults.listen(
      _onScanResults,
      onError: (e) => _handleBleError(e),
    );

    // When scan window ends, wait 2 s then restart (avoids battery drain from
    // continuous scanning while still being responsive)
    _isScanningsub?.cancel();
    _isScanningsSub = FlutterBluePlus.isScanning.listen((scanning) {
      if (!scanning && _running) {
        _scanRestartTimer?.cancel();
        _scanRestartTimer = Timer(const Duration(seconds: 2), _startScanWindow);
      }
    });
  }

  // Alias to fix typo-safe naming (both point to same subscription slot)
  StreamSubscription<bool>? _isScanningsSub;

  // ── Result processing ─────────────────────────────────────────────────────

  void _onScanResults(List<ScanResult> results) {
    for (final result in results) {
      // Check if this device advertises our exact target UUID
      final advertisedUuids = result.advertisementData.serviceUuids
          .map((g) => g.toString().toLowerCase())
          .toList();

      final isTargetBeacon =
          advertisedUuids.contains(AppConfig.targetBusUuid.toLowerCase());

      if (!isTargetBeacon) continue;

      _latestRssi = result.rssi;

      // Reset the "lost" timer every time we see the beacon
      _lostTimer?.cancel();
      _lostTimer = Timer(
        const Duration(seconds: _lostTimeoutSeconds),
        _onBeaconLost,
      );

      // Check signal strength threshold
      if (result.rssi >= AppConfig.rssiThresholdDbm) {
        if (!_beaconDetected) {
          _beaconDetected = true;
          _eventController.add(BeaconEvent(
            type: BeaconEventType.detected,
            rssi: result.rssi,
            beaconUuid: AppConfig.targetBusUuid,
            time: DateTime.now(),
          ));
        }
      } else {
        // Beacon visible but too weak — treat as "not aboard"
        if (_beaconDetected) {
          _beaconDetected = false;
          _eventController.add(BeaconEvent(
            type: BeaconEventType.lost,
            rssi: result.rssi,
            beaconUuid: AppConfig.targetBusUuid,
            time: DateTime.now(),
          ));
        }
      }
      break; // Only care about first match
    }
  }

  void _onBeaconLost() {
    _latestRssi = null;
    if (_beaconDetected) {
      _beaconDetected = false;
      _eventController.add(BeaconEvent(
        type: BeaconEventType.lost,
        rssi: -120, // sentinel "out of range" value
        beaconUuid: AppConfig.targetBusUuid,
        time: DateTime.now(),
      ));
    }
  }

  // ── Error handling ────────────────────────────────────────────────────────

  void _handleBleError(dynamic e) {
    // Log and surface to console — in production, pipe to crashlytics/sentry
    // ignore: avoid_print
    print('[BleScannerService] Error: $e');
    // Retry after a short back-off
    if (_running) {
      _scanRestartTimer?.cancel();
      _scanRestartTimer =
          Timer(const Duration(seconds: 5), _startScanWindow);
    }
  }
}
