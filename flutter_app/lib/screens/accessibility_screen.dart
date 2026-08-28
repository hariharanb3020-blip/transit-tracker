/// accessibility_screen.dart
/// --------------------------
/// UI panel for the accessibility (TTS) module.
///
/// Features:
///   - Toggle to enable/disable the arrival detector
///   - Live BLE status indicator (bus stop in range, bus approaching)
///   - Scrollable announcement history log
///   - "Repeat last announcement" button (large tap target: ≥ 44pt)
///   - All interactive elements have Semantics labels for VoiceOver / TalkBack
///   - High-contrast dark theme with large text
library;

import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';

import '../models/bus_arrival.dart';
import '../services/arrival_detector_service.dart';
import '../services/tts_service.dart';

// ── Log entry ─────────────────────────────────────────────────────────────────

class _LogEntry {
  final String text;
  final DateTime time;
  final bool isArrival;
  _LogEntry(this.text, {required this.time, this.isArrival = false});
}

// ── Screen ────────────────────────────────────────────────────────────────────

class AccessibilityScreen extends StatefulWidget {
  const AccessibilityScreen({super.key});

  @override
  State<AccessibilityScreen> createState() => _AccessibilityScreenState();
}

class _AccessibilityScreenState extends State<AccessibilityScreen> {
  // ── Services ───────────────────────────────────────────────────────────────
  late final TtsService _ttsService;
  late final ArrivalDetectorService _detectorService;

  // ── State ──────────────────────────────────────────────────────────────────
  bool _accessibilityEnabled = false;
  bool _busStopInRange = false;
  bool _busApproaching = false;
  BusArrival? _lastArrival;
  final List<_LogEntry> _log = [];
  StreamSubscription<BusArrival>? _arrivalSub;

  // ── Demo bus stop UUID (in production, scanned from QR / NFC at the stop)
  static const String _demoBusStopUuid =
      'ffffffff-ffff-ffff-ffff-ffffffffffff';

  @override
  void initState() {
    super.initState();
    _ttsService = TtsService();
    _detectorService = ArrivalDetectorService(ttsService: _ttsService)
      ..busStopUuid = _demoBusStopUuid;

    _arrivalSub = _detectorService.arrivalEvents.listen(_onArrival);
  }

  @override
  void dispose() {
    _arrivalSub?.cancel();
    _detectorService.dispose();
    super.dispose();
  }

  // ── Callbacks ──────────────────────────────────────────────────────────────

  void _onArrival(BusArrival arrival) {
    setState(() {
      _lastArrival = arrival;
      _busApproaching = true;
      _log.insert(
        0,
        _LogEntry(
          arrival.announcementText,
          time: arrival.detectedAt,
          isArrival: true,
        ),
      );
    });

    // Auto-clear "bus approaching" flag after 30 s
    Future.delayed(const Duration(seconds: 30), () {
      if (mounted) setState(() => _busApproaching = false);
    });
  }

  Future<void> _toggleAccessibility(bool enabled) async {
    setState(() => _accessibilityEnabled = enabled);
    if (enabled) {
      await _detectorService.start();
      _addLog('Accessibility mode started. Scanning for beacons…');
    } else {
      await _detectorService.stop();
      _addLog('Accessibility mode stopped.');
      setState(() {
        _busStopInRange = false;
        _busApproaching = false;
      });
    }
  }

  void _addLog(String text) {
    setState(() => _log.insert(0, _LogEntry(text, time: DateTime.now())));
  }

  Future<void> _repeatLastAnnouncement() async {
    if (_lastArrival == null) {
      await _ttsService.announceStatus('No announcement to repeat.');
      return;
    }
    // Clear cooldown so repeat always works
    _ttsService.clearCooldown(_lastArrival!.busBeaconUuid);
    await _ttsService.announceArrival(
      _lastArrival!.announcementText,
      busUuid: _lastArrival!.busBeaconUuid,
    );
  }

  // ── Demo: simulate dual-beacon detection for UI testing ───────────────────
  Future<void> _simulateArrival() async {
    const busUuid = '12345678-1234-5678-1234-56789abc0042';
    final arrival = BusArrival(
      lineName: '42',
      destination: 'Central Station',
      crowdedness: CrowdednessLevel.moderate,
      busBeaconUuid: busUuid,
      busStopBeaconUuid: _demoBusStopUuid,
      busRssi: -68,
      detectedAt: DateTime.now(),
    );

    // Clear cooldown so demo always speaks
    _ttsService.clearCooldown(busUuid);
    _onArrival(arrival);

    await _ttsService.announceArrival(
      arrival.announcementText,
      busUuid: busUuid,
    );
  }

  // ── UI ─────────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0D1117),
      appBar: AppBar(
        backgroundColor: const Color(0xFF161B22),
        title: const Row(
          children: [
            Icon(Icons.accessibility_new_rounded, color: Color(0xFF58A6FF), size: 26),
            SizedBox(width: 10),
            Text(
              'Accessibility Mode',
              style: TextStyle(color: Colors.white, fontWeight: FontWeight.w600),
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
            // ── Enable toggle ──────────────────────────────────────────────
            _buildToggleCard(),
            const SizedBox(height: 16),

            // ── Beacon status ──────────────────────────────────────────────
            if (_accessibilityEnabled) ...[
              _buildBeaconStatusCard(),
              const SizedBox(height: 16),
            ],

            // ── Last arrival card ──────────────────────────────────────────
            if (_lastArrival != null) ...[
              _buildArrivalCard(),
              const SizedBox(height: 16),
            ],

            // ── Controls ───────────────────────────────────────────────────
            _buildControlRow(),
            const SizedBox(height: 24),

            // ── Log ───────────────────────────────────────────────────────
            _buildLog(),
          ],
        ),
      ),
    );
  }

  // ── Widgets ───────────────────────────────────────────────────────────────

  Widget _buildToggleCard() {
    return Semantics(
      label: _accessibilityEnabled
          ? 'Accessibility mode is ON. Toggle to disable.'
          : 'Accessibility mode is OFF. Toggle to enable bus arrival announcements.',
      toggled: _accessibilityEnabled,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
        decoration: BoxDecoration(
          color: const Color(0xFF161B22),
          borderRadius: BorderRadius.circular(16),
          border: Border.all(
            color: _accessibilityEnabled
                ? const Color(0xFF3FB950)
                : const Color(0xFF30363D),
            width: 1.5,
          ),
        ),
        child: Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    _accessibilityEnabled ? '🔊 Announcements ON' : '🔇 Announcements OFF',
                    style: const TextStyle(
                      color: Colors.white,
                      fontSize: 17,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    _accessibilityEnabled
                        ? 'Will announce when your bus arrives at this stop.'
                        : 'Enable to hear bus arrival announcements.',
                    style: const TextStyle(color: Color(0xFF8B949E), fontSize: 13),
                  ),
                ],
              ),
            ),
            // Large switch target (≥ 44pt as per iOS HIG)
            Transform.scale(
              scale: 1.1,
              child: Switch(
                value: _accessibilityEnabled,
                onChanged: _toggleAccessibility,
                activeColor: const Color(0xFF3FB950),
                thumbColor: WidgetStateProperty.all(Colors.white),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildBeaconStatusCard() {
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
            'Beacon Status',
            style: TextStyle(
              color: Color(0xFF8B949E),
              fontSize: 13,
              fontWeight: FontWeight.w600,
              letterSpacing: 0.5,
            ),
          ),
          const SizedBox(height: 12),
          _beaconRow(
            icon: Icons.location_on_rounded,
            label: 'Bus Stop Beacon',
            active: _busStopInRange,
            semanticLabel: _busStopInRange
                ? 'Bus stop beacon detected. You are at the stop.'
                : 'Bus stop beacon not yet detected.',
          ),
          const SizedBox(height: 10),
          _beaconRow(
            icon: Icons.directions_bus_rounded,
            label: 'Approaching Bus',
            active: _busApproaching,
            semanticLabel: _busApproaching
                ? 'Bus approaching detected.'
                : 'No bus detected yet.',
          ),
        ],
      ),
    );
  }

  Widget _beaconRow({
    required IconData icon,
    required String label,
    required bool active,
    required String semanticLabel,
  }) {
    final color = active ? const Color(0xFF3FB950) : const Color(0xFF8B949E);
    return Semantics(
      label: semanticLabel,
      child: Row(
        children: [
          Icon(icon, color: color, size: 20),
          const SizedBox(width: 10),
          Text(label, style: TextStyle(color: color, fontSize: 14)),
          const Spacer(),
          Container(
            width: 10,
            height: 10,
            decoration: BoxDecoration(
              color: color,
              shape: BoxShape.circle,
              boxShadow: active
                  ? [BoxShadow(color: color.withOpacity(0.6), blurRadius: 6)]
                  : null,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildArrivalCard() {
    final a = _lastArrival!;
    return Semantics(
      label: 'Last announcement: ${a.announcementText}',
      child: Container(
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: const Color(0xFF1C2128),
          borderRadius: BorderRadius.circular(16),
          border: Border.all(color: const Color(0xFF388BFD).withOpacity(0.5), width: 1.5),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.volume_up_rounded, color: Color(0xFF58A6FF), size: 20),
                const SizedBox(width: 8),
                const Text(
                  'Last Announcement',
                  style: TextStyle(
                    color: Color(0xFF58A6FF),
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const Spacer(),
                // Crowdedness badge
                _crowdednessBadge(a.crowdedness),
              ],
            ),
            const SizedBox(height: 12),
            Text(
              a.announcementText,
              style: const TextStyle(
                color: Color(0xFFE6EDF3),
                fontSize: 16,
                height: 1.5,
                fontWeight: FontWeight.w500,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _crowdednessBadge(CrowdednessLevel level) {
    final color = switch (level) {
      CrowdednessLevel.light => const Color(0xFF3FB950),
      CrowdednessLevel.moderate => const Color(0xFFD29922),
      CrowdednessLevel.full => const Color(0xFFDA3633),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: color.withOpacity(0.15),
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: color.withOpacity(0.5)),
      ),
      child: Text(
        level.backendLabel,
        style: TextStyle(color: color, fontSize: 11, fontWeight: FontWeight.w600),
      ),
    );
  }

  Widget _buildControlRow() {
    return Row(
      children: [
        // ── Repeat last announcement (primary a11y button) ────────────────
        Expanded(
          flex: 2,
          child: Semantics(
            label: 'Repeat last bus announcement',
            button: true,
            child: SizedBox(
              height: 56, // ≥44pt — iOS HIG minimum touch target
              child: ElevatedButton.icon(
                onPressed: _repeatLastAnnouncement,
                icon: const Icon(Icons.replay_rounded, size: 22),
                label: const Text(
                  'Repeat',
                  style: TextStyle(fontSize: 15, fontWeight: FontWeight.w600),
                ),
                style: ElevatedButton.styleFrom(
                  backgroundColor: const Color(0xFF1F6FEB),
                  foregroundColor: Colors.white,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12),
                  ),
                ),
              ),
            ),
          ),
        ),
        const SizedBox(width: 12),

        // ── Simulate (for demo / testing without hardware) ────────────────
        Expanded(
          flex: 1,
          child: Semantics(
            label: 'Simulate bus arrival for testing',
            button: true,
            child: SizedBox(
              height: 56,
              child: OutlinedButton(
                onPressed: _simulateArrival,
                style: OutlinedButton.styleFrom(
                  foregroundColor: const Color(0xFF8B949E),
                  side: const BorderSide(color: Color(0xFF30363D)),
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12),
                  ),
                ),
                child: const Text('Demo', style: TextStyle(fontSize: 13)),
              ),
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildLog() {
    if (_log.isEmpty) {
      return const Center(
        child: Padding(
          padding: EdgeInsets.symmetric(vertical: 24),
          child: Text(
            'No announcements yet.',
            style: TextStyle(color: Color(0xFF8B949E), fontSize: 14),
          ),
        ),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'ANNOUNCEMENT LOG',
          style: TextStyle(
            color: Color(0xFF8B949E),
            fontSize: 11,
            fontWeight: FontWeight.bold,
            letterSpacing: 1.5,
          ),
        ),
        const SizedBox(height: 10),
        ...(_log.take(10).map((entry) => _LogTile(entry: entry))),
      ],
    );
  }
}

// ── Log tile widget ───────────────────────────────────────────────────────────

class _LogTile extends StatelessWidget {
  final _LogEntry entry;
  const _LogTile({required this.entry});

  @override
  Widget build(BuildContext context) {
    final timeStr =
        '${entry.time.hour.toString().padLeft(2, '0')}:'
        '${entry.time.minute.toString().padLeft(2, '0')}:'
        '${entry.time.second.toString().padLeft(2, '0')}';

    return Semantics(
      label: '${entry.isArrival ? "Arrival announcement" : "Status"} at $timeStr: ${entry.text}',
      child: Container(
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: entry.isArrival
              ? const Color(0xFF1C2128)
              : const Color(0xFF161B22),
          borderRadius: BorderRadius.circular(10),
          border: Border.all(
            color: entry.isArrival
                ? const Color(0xFF388BFD).withOpacity(0.3)
                : const Color(0xFF30363D),
          ),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(
              entry.isArrival
                  ? Icons.volume_up_rounded
                  : Icons.info_outline_rounded,
              color: entry.isArrival
                  ? const Color(0xFF58A6FF)
                  : const Color(0xFF8B949E),
              size: 16,
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                entry.text,
                style: const TextStyle(
                  color: Color(0xFFE6EDF3),
                  fontSize: 13,
                  height: 1.4,
                ),
              ),
            ),
            const SizedBox(width: 8),
            Text(
              timeStr,
              style: const TextStyle(
                color: Color(0xFF8B949E),
                fontSize: 11,
                fontFamily: 'monospace',
              ),
            ),
          ],
        ),
      ),
    );
  }
}
