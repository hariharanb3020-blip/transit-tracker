/// main.dart
/// ----------
/// App entry point.
///
/// Responsibilities:
///   1. Initialise Flutter engine bindings
///   2. Register the background service (must happen before runApp)
///   3. Launch the Material app
///
/// HOW TO RUN
/// ----------
///   flutter pub get
///   flutter run                 # debug on connected device
///   flutter run --release       # production build (background works reliably)
///
/// IMPORTANT: Background BLE scanning requires a *physical device*.
/// Emulators do not have Bluetooth hardware.
library;

import 'package:flutter/material.dart';
import 'services/transit_tracker_service.dart';
import 'screens/home_screen.dart';
import 'screens/accessibility_screen.dart';

Future<void> main() async {
  // Required before any async work or plugin use in main()
  WidgetsFlutterBinding.ensureInitialized();

  // Register & configure the flutter_background_service.
  // This does NOT start the service — the user triggers that via the UI.
  await initBackgroundService();

  runApp(const TransitTrackerApp());
}

class TransitTrackerApp extends StatelessWidget {
  const TransitTrackerApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Transit Tracker',
      debugShowCheckedModeBanner: false,
      theme: ThemeData.dark().copyWith(
        scaffoldBackgroundColor: const Color(0xFF0D1117),
        colorScheme: const ColorScheme.dark(
          primary: Color(0xFF58A6FF),
          secondary: Color(0xFF3FB950),
          surface: Color(0xFF161B22),
        ),
        useMaterial3: true,
      ),
      home: const _RootShell(),
    );
  }
}

/// Root shell with bottom navigation between tracking and accessibility views.
class _RootShell extends StatefulWidget {
  const _RootShell();
  @override
  State<_RootShell> createState() => _RootShellState();
}

class _RootShellState extends State<_RootShell> {
  int _currentIndex = 0;

  static const _screens = [
    HomeScreen(),
    AccessibilityScreen(),
  ];

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: IndexedStack(
        // IndexedStack keeps both screens alive so BLE scans aren't interrupted
        // when the user switches tabs.
        index: _currentIndex,
        children: _screens,
      ),
      bottomNavigationBar: NavigationBar(
        backgroundColor: const Color(0xFF161B22),
        indicatorColor: const Color(0xFF1F6FEB).withOpacity(0.25),
        selectedIndex: _currentIndex,
        onDestinationSelected: (i) => setState(() => _currentIndex = i),
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.directions_bus_outlined),
            selectedIcon: Icon(Icons.directions_bus_rounded, color: Color(0xFF58A6FF)),
            label: 'Tracker',
          ),
          NavigationDestination(
            icon: Icon(Icons.accessibility_new_outlined),
            selectedIcon: Icon(Icons.accessibility_new_rounded, color: Color(0xFF58A6FF)),
            label: 'Accessibility',
          ),
        ],
      ),
    );
  }
}
