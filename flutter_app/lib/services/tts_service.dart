/// tts_service.dart
/// -----------------
/// Text-to-Speech engine for the accessibility module.
///
/// Responsibilities:
///   ┌──────────────────────────────────────────────────────────────────────┐
///   │  1. Engine lifecycle    Init, warm-up, error recovery, dispose       │
///   │  2. Priority queue      High-priority cues interrupt lower ones       │
///   │  3. Interruption        stop() → speak() for urgent announcements    │
///   │  4. Volume              Reads system accessibility volume on Android; │
///   │                         uses max volume on iOS (VoiceOver controls)  │
///   │  5. Cooldown            Same bus won't be re-announced for 60 s      │
///   │  6. VoiceOver bridge    SemanticsService.announce fires in parallel  │
///   │                         so VoiceOver users hear it too               │
///   └──────────────────────────────────────────────────────────────────────┘
///
/// DESIGN NOTE — Two-layer TTS
/// ───────────────────────────
/// flutter_tts   → drives the audio output directly (works even with screen
///                 reader off). This is the primary channel.
/// SemanticsService.announce → posts the text to the OS accessibility tree.
///   - On iOS: VoiceOver speaks it through its own audio channel.
///   - On Android: TalkBack queues it.
///   Both channels play simultaneously only if the OS screen reader is active.
///   If it's not, only flutter_tts speaks.
library;

import 'dart:async';
import 'dart:collection';
import 'dart:io' show Platform;

import 'package:flutter/semantics.dart';
import 'package:flutter_tts/flutter_tts.dart';

// ── Announcement priority ─────────────────────────────────────────────────────

enum AnnouncementPriority {
  /// Informational: queued behind any currently speaking message.
  normal,

  /// Bus arrival: interrupts whatever is currently playing.
  /// Use for time-sensitive safety information.
  high,
}

// ── Queued item ───────────────────────────────────────────────────────────────

class _QueuedAnnouncement {
  final String text;
  final AnnouncementPriority priority;
  final String? cooldownKey; // null = no deduplication
  _QueuedAnnouncement(this.text, this.priority, {this.cooldownKey});
}

// ── Service ───────────────────────────────────────────────────────────────────

class TtsService {
  // ── Engine ────────────────────────────────────────────────────────────────
  late final FlutterTts _tts;
  bool _engineReady = false;
  bool _isSpeaking = false;

  // ── Queue ─────────────────────────────────────────────────────────────────
  // Only one normal-priority item is held at a time to avoid stale queues.
  final Queue<_QueuedAnnouncement> _queue = Queue();

  // ── Cooldown tracker ──────────────────────────────────────────────────────
  // Maps cooldownKey → timestamp of last announcement.
  // Prevents the same bus arrival being announced every 2 seconds.
  final Map<String, DateTime> _cooldowns = {};

  /// How long before the same announcement can repeat (seconds).
  static const int _cooldownSeconds = 60;

  // ── Settings ──────────────────────────────────────────────────────────────

  /// Speech rate: 0.0 (slowest) to 1.0 (fastest).
  /// 0.45 is slightly slower than default — better for users who rely on audio.
  static const double _speechRate = 0.45;

  /// Pitch: 0.5 to 2.0. 1.0 = natural voice.
  static const double _pitch = 1.0;

  // ── Lifecycle ─────────────────────────────────────────────────────────────

  TtsService() {
    _tts = FlutterTts();
    _init();
  }

  Future<void> _init() async {
    // ── Language ──────────────────────────────────────────────────────────
    await _tts.setLanguage('en-US');

    // ── Rate & Pitch ──────────────────────────────────────────────────────
    await _tts.setSpeechRate(_speechRate);
    await _tts.setPitch(_pitch);

    // ── Volume ────────────────────────────────────────────────────────────
    // On Android the TTS engine respects the STREAM_MUSIC volume unless we
    // override it here. Setting 1.0 means "use the maximum the engine allows",
    // which is capped by the user's device volume knob — so we never override
    // the system accessibility volume.
    // On iOS, AVSpeechSynthesizer always obeys the ringer/accessibility volume.
    await _tts.setVolume(1.0);

    // ── iOS-specific: shared audio session ────────────────────────────────
    // Tell iOS to duck (lower) music/media while speaking and restore it after.
    // This ensures the announcement is audible even if headphones are connected.
    if (Platform.isIOS) {
      await _tts.setSharedInstance(true);
      await _tts.setIosAudioCategory(
        IosTextToSpeechAudioCategory.ambient,
        [
          IosTextToSpeechAudioCategoryOptions.allowBluetooth,
          IosTextToSpeechAudioCategoryOptions.allowBluetoothA2DP,
          IosTextToSpeechAudioCategoryOptions.mixWithOthers,
          IosTextToSpeechAudioCategoryOptions.duckOthers, // duck other audio
        ],
        IosTextToSpeechAudioMode.voicePrompt,
      );
    }

    // ── Android: queue mode flush ─────────────────────────────────────────
    // QUEUE_FLUSH = always replace queued speech rather than appending.
    // This prevents stale announcements accumulating behind a long utterance.
    if (Platform.isAndroid) {
      await _tts.setQueueMode(1); // 1 = QUEUE_FLUSH
    }

    // ── Callbacks ─────────────────────────────────────────────────────────
    _tts.setStartHandler(() {
      _isSpeaking = true;
    });

    _tts.setCompletionHandler(() {
      _isSpeaking = false;
      _processQueue(); // speak next item if any
    });

    _tts.setCancelHandler(() {
      _isSpeaking = false;
      _processQueue();
    });

    _tts.setErrorHandler((message) {
      // ignore: avoid_print
      print('[TtsService] Engine error: $message — attempting recovery');
      _isSpeaking = false;
      _recoverEngine();
    });

    // ── Warm up ───────────────────────────────────────────────────────────
    // Speak a silent string on first init to pre-load the TTS engine.
    // Without this, the first real announcement can have a 300–800 ms delay.
    await _tts.speak(' ');
    await Future.delayed(const Duration(milliseconds: 200));
    await _tts.stop();

    _engineReady = true;
    // ignore: avoid_print
    print('[TtsService] Engine ready.');
  }

  // ── Public API ────────────────────────────────────────────────────────────

  /// Speak [text] with the given [priority].
  ///
  /// - [priority] = high: immediately interrupts any current speech.
  /// - [priority] = normal: queued behind current speech.
  /// - [cooldownKey]: if non-null, the same key won't be spoken again for
  ///   [_cooldownSeconds] seconds (prevents flood of identical announcements).
  Future<void> speak(
    String text, {
    AnnouncementPriority priority = AnnouncementPriority.normal,
    String? cooldownKey,
  }) async {
    if (!_engineReady) {
      // ignore: avoid_print
      print('[TtsService] Engine not ready yet, dropping: "$text"');
      return;
    }

    // ── Cooldown check ────────────────────────────────────────────────────
    if (cooldownKey != null) {
      final lastSpoken = _cooldowns[cooldownKey];
      if (lastSpoken != null) {
        final elapsed = DateTime.now().difference(lastSpoken).inSeconds;
        if (elapsed < _cooldownSeconds) {
          // ignore: avoid_print
          print('[TtsService] Cooldown active for "$cooldownKey" '
              '(${_cooldownSeconds - elapsed}s remaining)');
          return;
        }
      }
      _cooldowns[cooldownKey] = DateTime.now();
    }

    final item = _QueuedAnnouncement(text, priority, cooldownKey: cooldownKey);

    if (priority == AnnouncementPriority.high) {
      // ── High priority: interrupt immediately ───────────────────────────
      _queue.clear();       // discard any pending normal items
      await _tts.stop();    // stop current speech
      await _speakItem(item);
    } else {
      // ── Normal priority: queue ─────────────────────────────────────────
      // Discard the previous queued item — only keep the latest pending
      // announcement to avoid stale information piling up.
      _queue.clear();
      _queue.add(item);
      if (!_isSpeaking) {
        _processQueue();
      }
    }

    // ── VoiceOver / TalkBack bridge ───────────────────────────────────────
    // Fire a parallel semantic announcement so users relying on system screen
    // readers also hear the message through their accessibility channel.
    _fireSemanticsAnnouncement(text);
  }

  /// Stop speaking immediately and clear the queue.
  Future<void> stop() async {
    _queue.clear();
    await _tts.stop();
    _isSpeaking = false;
  }

  /// Speak the bus arrival announcement.
  ///
  /// This is the main public method for the accessibility module.
  /// Uses [AnnouncementPriority.high] so it always interrupts lower-priority
  /// background messages (e.g., "Scanning for beacons…").
  ///
  /// The cooldown key is the bus beacon UUID so the same bus line won't
  /// be announced again for [_cooldownSeconds] seconds even if the signal
  /// keeps bouncing.
  Future<void> announceArrival(String announcementText, {required String busUuid}) async {
    // ignore: avoid_print
    print('[TtsService] Announcing: "$announcementText"');
    await speak(
      announcementText,
      priority: AnnouncementPriority.high,
      cooldownKey: 'arrival_$busUuid',
    );
  }

  /// Speak a low-key status message (e.g., "Scanning for beacons").
  /// Will not interrupt a running announcement.
  Future<void> announceStatus(String text) async {
    await speak(text, priority: AnnouncementPriority.normal);
  }

  /// Clear the cooldown for a specific bus UUID so it can be re-announced.
  /// Call this when the user explicitly requests a refresh.
  void clearCooldown(String busUuid) {
    _cooldowns.remove('arrival_$busUuid');
  }

  void dispose() {
    _tts.stop();
  }

  // ── Internal helpers ──────────────────────────────────────────────────────

  void _processQueue() {
    if (_queue.isEmpty || _isSpeaking) return;
    _speakItem(_queue.removeFirst());
  }

  Future<void> _speakItem(_QueuedAnnouncement item) async {
    try {
      // awaitSpeakCompletion=false: non-blocking; completion handled by callback
      await _tts.awaitSpeakCompletion(false);
      await _tts.speak(item.text);
    } catch (e) {
      // ignore: avoid_print
      print('[TtsService] speak() threw: $e');
      _isSpeaking = false;
    }
  }

  /// Post a Flutter semantics announcement in parallel with the TTS output.
  ///
  /// `SemanticsService.announce` integrates with:
  ///   - iOS VoiceOver (UIAccessibilityPostNotification)
  ///   - Android TalkBack (AccessibilityEvent.TYPE_ANNOUNCEMENT)
  ///
  /// A small delay is added because simultaneous focus changes on iOS can
  /// cause the announcement to be swallowed.
  void _fireSemanticsAnnouncement(String text) {
    Future.delayed(const Duration(milliseconds: 150), () {
      SemanticsService.announce(text, TextDirection.ltr);
    });
  }

  /// Attempt to recover the TTS engine after an error.
  Future<void> _recoverEngine() async {
    _engineReady = false;
    await Future.delayed(const Duration(seconds: 2));
    await _init();
  }
}
