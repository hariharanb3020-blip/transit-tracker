/// api_service.dart
/// -----------------
/// HTTP client for the FastAPI transit tracker backend.
///
/// Responsibilities:
///   - Serialize LocationPayload to JSON
///   - POST to /api/location
///   - Handle network errors gracefully (retry with exponential back-off)
///   - Surface upload success / failure events to callers
library;

import 'dart:convert';
import 'dart:async';
import 'package:http/http.dart' as http;
import '../config/app_config.dart';
import '../models/location_payload.dart';

// ── Result type ───────────────────────────────────────────────────────────────

class UploadResult {
  final bool success;
  final int? statusCode;
  final String? errorMessage;

  const UploadResult.ok(this.statusCode)
      : success = true,
        errorMessage = null;

  const UploadResult.err(this.errorMessage)
      : success = false,
        statusCode = null;

  @override
  String toString() => success
      ? 'UploadResult.ok(status=$statusCode)'
      : 'UploadResult.err($errorMessage)';
}

// ── Service ───────────────────────────────────────────────────────────────────

class ApiService {
  final http.Client _client;

  /// Inject a custom [http.Client] for testing; defaults to a real client.
  ApiService({http.Client? client}) : _client = client ?? http.Client();

  /// POST a single [LocationPayload] to the FastAPI backend.
  ///
  /// Implements a simple retry strategy:
  ///   - 1st attempt: immediately
  ///   - 2nd attempt: after 2 s
  ///   - 3rd attempt: after 4 s
  /// After 3 failures, gives up and returns UploadResult.err.
  Future<UploadResult> postLocation(LocationPayload payload) async {
    const maxRetries = 3;
    const baseDelaySeconds = 2;

    for (int attempt = 1; attempt <= maxRetries; attempt++) {
      try {
        final result = await _doPost(payload);
        if (result.success) return result;

        // 4xx errors are not retriable (bad request / auth issues)
        if (result.statusCode != null &&
            result.statusCode! >= 400 &&
            result.statusCode! < 500) {
          return result;
        }
      } catch (_) {
        // Network error — will retry
      }

      if (attempt < maxRetries) {
        await Future.delayed(
          Duration(seconds: baseDelaySeconds * attempt),
        );
      }
    }

    return const UploadResult.err('All retry attempts exhausted');
  }

  Future<UploadResult> _doPost(LocationPayload payload) async {
    try {
      final response = await _client
          .post(
            Uri.parse(AppConfig.locationEndpoint),
            headers: {
              'Content-Type': 'application/json',
              'Accept': 'application/json',
            },
            body: jsonEncode(payload.toJson()),
          )
          .timeout(const Duration(seconds: 8));

      if (response.statusCode == 201) {
        return UploadResult.ok(response.statusCode);
      } else {
        return UploadResult.err(
          'HTTP ${response.statusCode}: ${response.body}',
        );
      }
    } on TimeoutException {
      return const UploadResult.err('Request timed out');
    } catch (e) {
      return UploadResult.err('Network error: $e');
    }
  }

  void dispose() => _client.close();
}
