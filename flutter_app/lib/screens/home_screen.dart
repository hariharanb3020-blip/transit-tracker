/// home_screen.dart
/// -----------------
/// Main UI — shows real-time tracking status, last upload, and controls.
/// Listens to the background service via service.on() message streams.
library;

import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_background_service/flutter_background_service.dart';
import 'package:permission_handler/permission_handler.dart';
import '../config/app_config.dart';
import '../services/location_service.dart';

class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  // ── State ─────────────────────────────────────────────────────────────────
  bool _serviceRunning = false;
  bool _beaconDetected = false;
  int? _lastRssi;
  double? _lastLat;
  double? _lastLon;
  String? _lastUploadTime;
  bool _lastUploadSuccess = false;
  int _uploadCount = 0;
  String _statusMessage = 'Press START to begin scanning';

  // Service message subscriptions
  StreamSubscription? _beaconDetectedSub;
  StreamSubscription? _beaconLostSub;
  StreamSubscription? _uploadResultSub;

  @override
  void initState() {
    super.initState();
    _checkServiceStatus();
    _subscribeToServiceEvents();
  }

  @override
  void dispose() {
    _beaconDetectedSub?.cancel();
    _beaconLostSub?.cancel();
    _uploadResultSub?.cancel();
    super.dispose();
  }

  // ── Background service communication ──────────────────────────────────────

  void _subscribeToServiceEvents() {
    final service = FlutterBackgroundService();

    _beaconDetectedSub = service.on('beaconDetected').listen((data) {
      if (!mounted) return;
      setState(() {
        _beaconDetected = true;
        _lastRssi = data?['rssi'] as int?;
        _statusMessage = '🚌 Aboard bus! Uploading every ${AppConfig.uploadIntervalSeconds}s';
      });
    });

    _beaconLostSub = service.on('beaconLost').listen((_) {
      if (!mounted) return;
      setState(() {
        _beaconDetected = false;
        _lastRssi = null;
        _statusMessage = '🔍 Scanning for bus beacon…';
      });
    });

    _uploadResultSub = service.on('uploadResult').listen((data) {
      if (!mounted || data == null) return;
      setState(() {
        _lastUploadSuccess = data['success'] == true;
        _lastLat = (data['latitude'] as num?)?.toDouble();
        _lastLon = (data['longitude'] as num?)?.toDouble();
        _lastRssi = data['rssi'] as int?;
        _lastUploadTime = _formatTime(data['timestamp'] as String?);
        if (_lastUploadSuccess) _uploadCount++;
      });
    });
  }

  Future<void> _checkServiceStatus() async {
    final running = await FlutterBackgroundService().isRunning();
    if (mounted) {
      setState(() {
        _serviceRunning = running;
        if (running) _statusMessage = '🔍 Scanning for bus beacon…';
      });
    }
  }

  // ── Actions ───────────────────────────────────────────────────────────────

  Future<void> _startTracking() async {
    // Step 1: Request all permissions
    final locationGranted = await LocationService.requestPermissions();
    if (!locationGranted) {
      _showSnackBar('Location permission required for tracking');
      return;
    }

    // Bluetooth permissions (handled by flutter_blue_plus internally on Android 12+,
    // but we explicitly check on older versions)
    final bluetoothStatus = await Permission.bluetoothScan.request();
    final bluetoothConnect = await Permission.bluetoothConnect.request();
    if (!bluetoothStatus.isGranted || !bluetoothConnect.isGranted) {
      _showSnackBar('Bluetooth permission required');
      return;
    }

    // Android 13+ notification permission (for foreground service notification)
    if (await Permission.notification.isDenied) {
      await Permission.notification.request();
    }

    // Step 2: Start the background service
    final service = FlutterBackgroundService();
    await service.startService();

    setState(() {
      _serviceRunning = true;
      _statusMessage = '🔍 Scanning for bus beacon…';
    });
  }

  Future<void> _stopTracking() async {
    FlutterBackgroundService().invoke('stopService');
    setState(() {
      _serviceRunning = false;
      _beaconDetected = false;
      _lastRssi = null;
      _statusMessage = 'Press START to begin scanning';
    });
  }

  // ── UI ────────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0D1117),
      appBar: AppBar(
        backgroundColor: const Color(0xFF161B22),
        title: const Row(
          children: [
            Icon(Icons.directions_bus_rounded, color: Color(0xFF58A6FF)),
            SizedBox(width: 8),
            Text(
              'Transit Tracker',
              style: TextStyle(
                color: Colors.white,
                fontWeight: FontWeight.w600,
                fontSize: 20,
              ),
            ),
          ],
        ),
        elevation: 0,
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // ── Status card ───────────────────────────────────────────────
            _StatusCard(
              serviceRunning: _serviceRunning,
              beaconDetected: _beaconDetected,
              statusMessage: _statusMessage,
              rssi: _lastRssi,
            ),
            const SizedBox(height: 16),

            // ── Last upload card ──────────────────────────────────────────
            if (_serviceRunning) ...[
              _UploadInfoCard(
                lat: _lastLat,
                lon: _lastLon,
                rssi: _lastRssi,
                time: _lastUploadTime,
                success: _lastUploadSuccess,
                uploadCount: _uploadCount,
              ),
              const SizedBox(height: 16),
            ],

            // ── Config info ───────────────────────────────────────────────
            _ConfigCard(),
            const SizedBox(height: 32),

            // ── Control button ────────────────────────────────────────────
            SizedBox(
              width: double.infinity,
              height: 56,
              child: ElevatedButton.icon(
                onPressed: _serviceRunning ? _stopTracking : _startTracking,
                icon: Icon(
                  _serviceRunning ? Icons.stop_rounded : Icons.play_arrow_rounded,
                  size: 28,
                ),
                label: Text(
                  _serviceRunning ? 'STOP TRACKING' : 'START TRACKING',
                  style: const TextStyle(
                    fontSize: 16,
                    fontWeight: FontWeight.bold,
                    letterSpacing: 1.2,
                  ),
                ),
                style: ElevatedButton.styleFrom(
                  backgroundColor: _serviceRunning
                      ? const Color(0xFFDA3633)
                      : const Color(0xFF238636),
                  foregroundColor: Colors.white,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12),
                  ),
                  elevation: 0,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  void _showSnackBar(String msg) {
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(msg), backgroundColor: Colors.red.shade700),
    );
  }

  String _formatTime(String? iso) {
    if (iso == null) return '--';
    final dt = DateTime.tryParse(iso)?.toLocal();
    if (dt == null) return '--';
    return '${dt.hour.toString().padLeft(2, '0')}:'
        '${dt.minute.toString().padLeft(2, '0')}:'
        '${dt.second.toString().padLeft(2, '0')}';
  }
}

// ── Sub-widgets ───────────────────────────────────────────────────────────────

class _StatusCard extends StatelessWidget {
  final bool serviceRunning;
  final bool beaconDetected;
  final String statusMessage;
  final int? rssi;

  const _StatusCard({
    required this.serviceRunning,
    required this.beaconDetected,
    required this.statusMessage,
    required this.rssi,
  });

  @override
  Widget build(BuildContext context) {
    final statusColor = !serviceRunning
        ? const Color(0xFF8B949E)
        : beaconDetected
            ? const Color(0xFF3FB950)
            : const Color(0xFF58A6FF);

    return Container(
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        color: const Color(0xFF161B22),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: statusColor.withOpacity(0.4), width: 1.5),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                width: 12,
                height: 12,
                decoration: BoxDecoration(
                  color: statusColor,
                  shape: BoxShape.circle,
                  boxShadow: [BoxShadow(color: statusColor.withOpacity(0.5), blurRadius: 6)],
                ),
              ),
              const SizedBox(width: 10),
              Text(
                serviceRunning ? (beaconDetected ? 'ABOARD BUS' : 'SCANNING') : 'STOPPED',
                style: TextStyle(
                  color: statusColor,
                  fontSize: 13,
                  fontWeight: FontWeight.bold,
                  letterSpacing: 1.5,
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Text(
            statusMessage,
            style: const TextStyle(color: Colors.white, fontSize: 16),
          ),
          if (rssi != null) ...[
            const SizedBox(height: 8),
            _RssiBar(rssi: rssi!),
          ],
        ],
      ),
    );
  }
}

class _RssiBar extends StatelessWidget {
  final int rssi;
  const _RssiBar({required this.rssi});

  @override
  Widget build(BuildContext context) {
    // Map RSSI -100..0 to 0..1
    final strength = ((rssi + 100) / 100).clamp(0.0, 1.0);
    final color = rssi >= -60
        ? const Color(0xFF3FB950)
        : rssi >= -75
            ? const Color(0xFFD29922)
            : const Color(0xFFDA3633);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          'Signal: ${rssi}dBm',
          style: const TextStyle(color: Color(0xFF8B949E), fontSize: 13),
        ),
        const SizedBox(height: 4),
        ClipRRect(
          borderRadius: BorderRadius.circular(4),
          child: LinearProgressIndicator(
            value: strength,
            backgroundColor: const Color(0xFF30363D),
            valueColor: AlwaysStoppedAnimation<Color>(color),
            minHeight: 8,
          ),
        ),
      ],
    );
  }
}

class _UploadInfoCard extends StatelessWidget {
  final double? lat;
  final double? lon;
  final int? rssi;
  final String? time;
  final bool success;
  final int uploadCount;

  const _UploadInfoCard({
    this.lat,
    this.lon,
    this.rssi,
    this.time,
    required this.success,
    required this.uploadCount,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: const Color(0xFF161B22),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFF30363D)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              const Text(
                'Last Upload',
                style: TextStyle(
                  color: Color(0xFF8B949E),
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                  letterSpacing: 0.5,
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: const Color(0xFF238636).withOpacity(0.2),
                  borderRadius: BorderRadius.circular(20),
                  border: Border.all(color: const Color(0xFF238636).withOpacity(0.5)),
                ),
                child: Text(
                  '$uploadCount sent',
                  style: const TextStyle(color: Color(0xFF3FB950), fontSize: 12),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          if (lat == null)
            const Text('No uploads yet', style: TextStyle(color: Color(0xFF8B949E)))
          else
            _infoRow('Lat', lat!.toStringAsFixed(6)),
          if (lon != null) _infoRow('Lon', lon!.toStringAsFixed(6)),
          if (time != null) _infoRow('Time', time!),
          _infoRow('Status', success ? '✅ 201 Created' : '❌ Failed'),
        ],
      ),
    );
  }

  Widget _infoRow(String label, String value) => Padding(
        padding: const EdgeInsets.only(bottom: 6),
        child: Row(
          children: [
            SizedBox(
              width: 56,
              child: Text(
                label,
                style: const TextStyle(color: Color(0xFF8B949E), fontSize: 13),
              ),
            ),
            Text(
              value,
              style: const TextStyle(color: Colors.white, fontSize: 13, fontFamily: 'monospace'),
            ),
          ],
        ),
      );
}

class _ConfigCard extends StatelessWidget {
  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: const Color(0xFF161B22),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFF30363D)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Text(
            'Configuration',
            style: TextStyle(
              color: Color(0xFF8B949E),
              fontSize: 13,
              fontWeight: FontWeight.w600,
              letterSpacing: 0.5,
            ),
          ),
          const SizedBox(height: 12),
          _row('Target UUID', AppConfig.targetBusUuid.substring(0, 18) + '…'),
          _row('RSSI Threshold', '${AppConfig.rssiThresholdDbm} dBm'),
          _row('Upload Interval', '${AppConfig.uploadIntervalSeconds}s'),
          _row('API Endpoint', AppConfig.locationEndpoint),
        ],
      ),
    );
  }

  Widget _row(String label, String value) => Padding(
        padding: const EdgeInsets.only(bottom: 6),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            SizedBox(
              width: 110,
              child: Text(label, style: const TextStyle(color: Color(0xFF8B949E), fontSize: 12)),
            ),
            Expanded(
              child: Text(
                value,
                style: const TextStyle(color: Color(0xFFE6EDF3), fontSize: 12, fontFamily: 'monospace'),
              ),
            ),
          ],
        ),
      );
}
