/// location_service.dart
/// ----------------------
/// Thin wrapper around the `geolocator` package.
///
/// Provides:
///   - A single `getCurrentPosition()` call used by the upload loop
///   - Permission checks with clear error messages
///   - Caching the last known position so uploads can proceed even if GPS
///     is momentarily unavailable (common inside vehicles / tunnels)
library;

import 'package:geolocator/geolocator.dart';

class LocationService {
  Position? _lastKnownPosition;

  /// Returns the device's current GPS coordinates.
  ///
  /// Falls back to the last known cached position if GPS is unavailable.
  /// Returns null only if no position has ever been obtained.
  Future<Position?> getCurrentPosition() async {
    try {
      final position = await Geolocator.getCurrentPosition(
        // High accuracy = GPS chip + network. Use LocationAccuracy.medium
        // to reduce battery use if sub-10 m precision isn't needed.
        locationSettings: const LocationSettings(
          accuracy: LocationAccuracy.high,
          timeLimit: Duration(seconds: 10),
        ),
      );
      _lastKnownPosition = position;
      return position;
    } on LocationServiceDisabledException {
      // GPS is turned off — try to return last known value
      // ignore: avoid_print
      print('[LocationService] GPS disabled, using cached position');
      return _lastKnownPosition;
    } on PermissionDeniedException catch (e) {
      // ignore: avoid_print
      print('[LocationService] Permission denied: $e');
      return null;
    } catch (e) {
      // Network or timeout error — return cached value
      // ignore: avoid_print
      print('[LocationService] Error getting position: $e — using cache');
      return _lastKnownPosition;
    }
  }

  /// Checks and requests all required location permissions.
  ///
  /// Returns true if the app has permission to use location in the background,
  /// false otherwise. Call this before starting the tracking service.
  static Future<bool> requestPermissions() async {
    // Step 1: Check if location service is enabled at the OS level
    final serviceEnabled = await Geolocator.isLocationServiceEnabled();
    if (!serviceEnabled) {
      // ignore: avoid_print
      print('[LocationService] Location services disabled on device.');
      return false;
    }

    // Step 2: Check / request foreground location permission
    LocationPermission permission = await Geolocator.checkPermission();
    if (permission == LocationPermission.denied) {
      permission = await Geolocator.requestPermission();
      if (permission == LocationPermission.denied) {
        // ignore: avoid_print
        print('[LocationService] Foreground location permission denied.');
        return false;
      }
    }

    if (permission == LocationPermission.deniedForever) {
      // ignore: avoid_print
      print('[LocationService] Location permission permanently denied.');
      // Direct the user to app settings
      await Geolocator.openAppSettings();
      return false;
    }

    // Step 3: For background tracking, we need "always" permission.
    // On Android this shows an additional rationale dialog.
    // On iOS this maps to NSLocationAlwaysAndWhenInUseUsageDescription.
    //
    // Note: On Android 10+, the user must explicitly choose
    // "Allow all the time" in Settings; we cannot force this dialog.
    if (permission != LocationPermission.always) {
      // ignore: avoid_print
      print(
        '[LocationService] Only "while-in-use" granted. '
        'Background location needed for full functionality. '
        'Please grant "Allow all the time" in Settings.',
      );
      // Still return true — app works in foreground; background tracking
      // will be limited on Android 10+ without "always" permission.
    }

    return true;
  }
}
