/// transit_tracker_service.dart
/// ------------------------------
/// Orchestrator that wires BLE + GPS + API together inside the
/// flutter_background_service isolate.
///
/// Flow:
///   1. BleScannerService detects bus beacon with RSSI ≥ threshold
///   2. TransitTrackerService starts a 10-second periodic timer
///   3. Each tick: get GPS → build LocationPayload → POST to FastAPI
///   4. When beacon is lost, the timer is cancelled
///
/// This file also contains:
///   - initBackgroundService()  → call from main() before runApp()
///   - onBackgroundStart()      → entry point for the background isolate
///     (annotated @pragma so the compiler doesn't tree-shake it)
library;

import 'dart:async';
import 'dart:ui';
import 'package:flutter/foundation.dart';
import 'package:flutter_background_service/flutter_background_service.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:geolocator/geolocator.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:uuid/uuid.dart';

import '../config/app_config.dart';
import '../models/location_payload.dart';
import 'api_service.dart';
import 'ble_scanner_service.dart';
import 'location_service.dart';

// ── Background isolate entry point ────────────────────────────────────────────

/// Called by flutter_background_service when the service starts.
/// MUST be a top-level function and MUST have this pragma.
@pragma('vm:entry-point')
void onBackgroundStart(ServiceInstance service) async {
  // Required for plugin method channels to work in background isolate
  DartPluginRegistrant.ensureInitialized();

  // ── Android foreground notification ──────────────────────────────────────
  // Android 8+ requires a visible notification to keep the service alive.
  if (service is AndroidServiceInstance) {
    // Listen for UI commands to promote/demote foreground state
    service.on('setForeground').listen((_) {
      service.setAsForegroundService();
    });
    service.on('setBackground').listen((_) {
      service.setAsBackgroundService();
    });

    // Start as foreground immediately so Android doesn't kill us
    service.setForegroundNotificationInfo(
      title: 'Transit Tracker',
      content: 'Scanning for your bus…',
    );
  }

  // ── Dependency setup ──────────────────────────────────────────────────────
  final prefs = await SharedPreferences.getInstance();
  // Retrieve or generate a stable device ID
  String userId = prefs.getString('user_id') ?? const Uuid().v4();
  await prefs.setString('user_id', userId);

  final locationService = LocationService();
  final apiService = ApiService();
  final bleScanner = BleScannerService();

  Timer? uploadTimer;

  // ── Handle stop command from UI ───────────────────────────────────────────
  service.on('stopService').listen((_) async {
    debugPrint('[Background] Stop command received.');
    uploadTimer?.cancel();
    await bleScanner.stop();
    bleScanner.dispose();
    apiService.dispose();
    await service.stopSelf();
  });

  // ── React to beacon events ────────────────────────────────────────────────
  bleScanner.beaconEvents.listen((event) async {
    switch (event.type) {
      case BeaconEventType.detected:
        debugPrint('[Background] Beacon DETECTED (rssi=${event.rssi}dBm) — starting upload loop');

        // Update foreground notification
        if (service is AndroidServiceInstance) {
          service.setForegroundNotificationInfo(
            title: 'Transit Tracker — On Bus 🚌',
            content: 'Uploading location every ${AppConfig.uploadIntervalSeconds}s',
          );
        }

        // Notify the UI so it can update its display
        service.invoke('beaconDetected', {'rssi': event.rssi});

        // Cancel any existing timer before creating a new one
        uploadTimer?.cancel();

        // ── 10-second periodic upload loop ────────────────────────────────
        uploadTimer = Timer.periodic(
          Duration(seconds: AppConfig.uploadIntervalSeconds),
          (_) async {
            await _uploadLocationPing(
              userId: userId,
              beaconUuid: event.beaconUuid,
              rssi: bleScanner.latestRssi ?? event.rssi,
              locationService: locationService,
              apiService: apiService,
              service: service,
            );
          },
        );

        // Fire immediately on detection (don't wait for first 10 s tick)
        await _uploadLocationPing(
          userId: userId,
          beaconUuid: event.beaconUuid,
          rssi: event.rssi,
          locationService: locationService,
          apiService: apiService,
          service: service,
        );

      case BeaconEventType.lost:
        debugPrint('[Background] Beacon LOST — pausing upload loop');
        uploadTimer?.cancel();
        uploadTimer = null;

        if (service is AndroidServiceInstance) {
          service.setForegroundNotificationInfo(
            title: 'Transit Tracker',
            content: 'Scanning for your bus…',
          );
        }

        service.invoke('beaconLost', {});
    }
  });

  // Start scanning
  await bleScanner.start();
  debugPrint('[Background] BLE scanning started — target UUID: ${AppConfig.targetBusUuid}');
}

// ── Upload helper ─────────────────────────────────────────────────────────────

/// Grabs current GPS coordinates and POSTs them to the FastAPI backend.
/// Called every [AppConfig.uploadIntervalSeconds] seconds while aboard the bus.
Future<void> _uploadLocationPing({
  required String userId,
  required String beaconUuid,
  required int rssi,
  required LocationService locationService,
  required ApiService apiService,
  required ServiceInstance service,
}) async {
  // Get GPS
  final Position? position = await locationService.getCurrentPosition();
  if (position == null) {
    debugPrint('[Upload] GPS unavailable — skipping tick');
    return;
  }

  // Build payload (mirrors FastAPI LocationPayload Pydantic model)
  final payload = LocationPayload(
    userId: userId,
    beaconUuid: beaconUuid,
    latitude: position.latitude,
    longitude: position.longitude,
    rssiStrength: rssi,
    timestamp: DateTime.now(),
  );

  debugPrint('[Upload] Sending: $payload');

  // POST to FastAPI
  final result = await apiService.postLocation(payload);

  // Relay result to UI isolate via service.invoke message passing
  service.invoke('uploadResult', {
    'success': result.success,
    'statusCode': result.statusCode,
    'error': result.errorMessage,
    'latitude': position.latitude,
    'longitude': position.longitude,
    'rssi': rssi,
    'timestamp': DateTime.now().toIso8601String(),
  });

  if (result.success) {
    debugPrint('[Upload] ✅ Success (HTTP ${result.statusCode})');
  } else {
    debugPrint('[Upload] ❌ Failed: ${result.errorMessage}');
  }
}

// ── Initialiser (call from main()) ────────────────────────────────────────────

/// Configures and registers the background service.
/// Must be called before runApp() in main().
Future<void> initBackgroundService() async {
  final service = FlutterBackgroundService();

  // ── Android: create notification channel ─────────────────────────────────
  // Required on Android 8.0+ (API 26+) before showing any notification.
  const AndroidNotificationChannel channel = AndroidNotificationChannel(
    AppConfig.notificationChannelId,
    AppConfig.notificationChannelName,
    description: 'Transit Tracker background scanning service',
    importance: Importance.low, // Low = no sound, minimal intrusion
  );

  final FlutterLocalNotificationsPlugin flutterLocalNotificationsPlugin =
      FlutterLocalNotificationsPlugin();

  await flutterLocalNotificationsPlugin
      .resolvePlatformSpecificImplementation<
          AndroidFlutterLocalNotificationsPlugin>()
      ?.createNotificationChannel(channel);

  // ── Configure the service ─────────────────────────────────────────────────
  await service.configure(
    // ── Android ────────────────────────────────────────────────────────────
    androidConfiguration: AndroidConfiguration(
      onStart: onBackgroundStart,
      autoStart: false,         // Start only when user taps "Start Tracking"
      isForegroundMode: true,   // Required to keep alive in background
      // Must match android:foregroundServiceType in AndroidManifest.xml
      foregroundServiceTypes: [
        AndroidForegroundType.location,
        AndroidForegroundType.connectedDevice, // covers BLE
      ],
      notificationChannelId: AppConfig.notificationChannelId,
      initialNotificationTitle: 'Transit Tracker',
      initialNotificationContent: 'Initialising…',
      foregroundServiceNotificationId: AppConfig.foregroundNotificationId,
    ),
    // ── iOS ─────────────────────────────────────────────────────────────────
    iosConfiguration: IosConfiguration(
      autoStart: false,
      onForeground: onBackgroundStart,
      onBackground: _onIosBackground,
    ),
  );
}

/// iOS requires a separate background handler.
/// flutter_background_service uses BGTaskScheduler on iOS 13+.
@pragma('vm:entry-point')
Future<bool> _onIosBackground(ServiceInstance service) async {
  WidgetsFlutterBinding.ensureInitialized();
  DartPluginRegistrant.ensureInitialized();
  return true;
}
