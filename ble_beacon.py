"""
ble_beacon.py
=============
BLE Beacon Simulator — Crowdsourced Transit Tracker
----------------------------------------------------
Simulates a BLE beacon installed on a bus using the `bless` library.
`bless` creates a real GATT peripheral that advertises a custom service UUID,
scannable with any BLE app (e.g., nRF Connect, LightBlue).

USAGE
-----
    python ble_beacon.py                          # default Bus Line 42 UUID
    python ble_beacon.py --uuid <your-uuid>       # custom UUID
    python ble_beacon.py --line 7 --name "Bus 7"  # named bus

HOW TO START THE SERVER (see bottom of file for argparse entry point)
---------------------------------------------------------------------
    python ble_beacon.py

PLATFORM NOTES
--------------
    Windows   : Requires Windows 10 1809+ (Build 17763+) for WinRT BLE API.
                Run terminal as Administrator if permission errors occur.
    macOS     : Grant Bluetooth permission in System Preferences > Privacy > Bluetooth.
                Tested on macOS 12+ (Monterey and above).
    Linux/Pi  : Requires BlueZ ≥ 5.55.  Run with `sudo` if adapter access fails.
                Install: sudo apt-get install bluez bluez-tools

INSTALL DEPENDENCIES
--------------------
    pip install bless

VERIFY YOUR ADAPTER
-------------------
    Windows : Settings > Devices > Bluetooth — must show adapter
    macOS   : System Information > Bluetooth > Bluetooth Low Energy
    Linux   : hciconfig -a   (adapter should show UP RUNNING)
"""

import asyncio
import logging
import signal
import sys
import argparse
import platform
from datetime import datetime

# ---------------------------------------------------------------------------
# Platform guard — BLE advertising (peripheral mode) is not supported on
# Windows via any public API. bless 0.3.0 requires `pysetupdi` which is an
# internal Windows SDK wrapper that is not available on PyPI.
#
# On Windows, use soft_beacon.py instead — it simulates the same behaviour
# by posting directly to the FastAPI backend without requiring BLE hardware.
# ---------------------------------------------------------------------------
import platform as _platform

if _platform.system() == "Windows":
    print(
        "\n"
        "+------------------------------------------------------------------+\n"
        "|  ble_beacon.py is NOT supported on Windows                       |\n"
        "|                                                                  |\n"
        "|  Windows has no public API for BLE peripheral/advertising mode.  |\n"
        "|  The `bless` library requires an internal driver (pysetupdi)     |\n"
        "|  that is not available on PyPI.                                  |\n"
        "|                                                                  |\n"
        "|  [OK] Use soft_beacon.py instead - it does the same thing        |\n"
        "|       by hitting the FastAPI backend directly:                   |\n"
        "|                                                                  |\n"
        "|       python soft_beacon.py --passengers 10 --buses 3           |\n"
        "|                                                                  |\n"
        "|  [i]  For real BLE hardware, deploy ble_beacon.py on:           |\n"
        "|       - Raspberry Pi (Linux/BlueZ) -- recommended               |\n"
        "|       - macOS 12+ (Monterey or later)                           |\n"
        "+------------------------------------------------------------------+\n"
    )
    sys.exit(0)   # exit 0 = expected, not an error


# ---------------------------------------------------------------------------
# Optional import — give a clear error if bless is not installed on macOS/Linux
# ---------------------------------------------------------------------------
try:
    from bless import (
        BlessServer,
        BlessGATTCharacteristic,
        GATTCharacteristicProperties,
        GATTAttributePermissions,
    )
except ImportError as e:
    print(
        f"\n[ERROR] Failed to import bless: {e}\n\n"
        "Install it with:\n\n"
        "    pip install bless\n\n"
        "On Linux/Raspberry Pi also install:\n\n"
        "    sudo apt-get install bluez bluez-tools\n\n"
        "Then re-run this script.\n"
    )
    sys.exit(1)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("ble_beacon")


# ---------------------------------------------------------------------------
# Bus configuration
# ---------------------------------------------------------------------------

# This UUID uniquely identifies "Bus Line 42" on your BLE network.
# Passenger smartphones scan for this UUID to detect which bus they're on.
# Generate your own at: https://www.uuidgenerator.net/
DEFAULT_BUS_UUID = "12345678-1234-5678-1234-56789abc0042"

# A secondary characteristic UUID — carries readable metadata (bus line + timestamp)
METADATA_CHAR_UUID = "12345678-1234-5678-1234-56789abcffff"

# How often (seconds) to refresh the metadata characteristic value
BROADCAST_INTERVAL_SECONDS = 2


# ---------------------------------------------------------------------------
# Core broadcaster
# ---------------------------------------------------------------------------

class BusBeacon:
    """
    Manages the BLE GATT server lifecycle.

    Architecture:
        - One GATT Service  → identified by the bus UUID (advertised in scan response)
        - One Characteristic → readable by scanner apps, holds metadata bytes

    The bus UUID in the service advertisement is what passenger-app code
    (in store.py / router.py) looks for when logging a location ping.
    """

    def __init__(self, bus_uuid: str, bus_name: str, bus_line: str):
        self.bus_uuid = bus_uuid.lower()
        self.bus_name = bus_name
        self.bus_line = bus_line
        self.server: BlessServer | None = None
        self._stop_event = asyncio.Event()

    # ------------------------------------------------------------------
    # Build GATT service tree
    # ------------------------------------------------------------------

    async def _setup_gatt(self) -> None:
        """
        Create the GATT server with one service and one readable characteristic.

        Service UUID    = bus_uuid  (advertised in BLE scan responses)
        Characteristic  = METADATA_CHAR_UUID  (human-readable bus info)
        """
        gatt_tree = {
            self.bus_uuid: {                           # ← Bus service UUID
                METADATA_CHAR_UUID: {                  # ← Metadata characteristic
                    "Properties": (
                        GATTCharacteristicProperties.read |
                        GATTCharacteristicProperties.notify
                    ),
                    "Permissions": GATTAttributePermissions.readable,
                    "Value": self._build_metadata_bytes(),
                }
            }
        }

        self.server = BlessServer(name=self.bus_name)
        self.server.read_request_func = self._handle_read

        await self.server.add_gatt(gatt_tree)

    def _build_metadata_bytes(self) -> bytearray:
        """
        Encode bus metadata as UTF-8 bytes stored in the characteristic.
        Format: "Line:<line>|Time:<HH:MM:SS>"
        Scanners (nRF Connect, LightBlue) will display this when they read the char.
        """
        payload = f"Line:{self.bus_line}|Time:{datetime.now().strftime('%H:%M:%S')}"
        return bytearray(payload.encode("utf-8"))

    # ------------------------------------------------------------------
    # GATT read handler
    # ------------------------------------------------------------------

    def _handle_read(
        self,
        characteristic: BlessGATTCharacteristic,
        **kwargs,
    ) -> bytearray:
        """
        Called whenever a BLE central (phone) reads the metadata characteristic.
        Returns fresh metadata bytes so the timestamp is always current.
        """
        data = self._build_metadata_bytes()
        log.info("READ request → returning: %s", data.decode())
        return data

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Start the GATT server and begin advertising."""
        log.info("Setting up GATT service for %s (UUID: %s)", self.bus_name, self.bus_uuid)
        await self._setup_gatt()

        try:
            await self.server.start()
        except Exception as exc:
            _handle_adapter_error(exc)
            return

        log.info("✅ Beacon is LIVE — advertising as '%s'", self.bus_name)
        log.info("   Service UUID : %s", self.bus_uuid)
        log.info("   Platform     : %s %s", platform.system(), platform.release())
        log.info("   Scan with nRF Connect or LightBlue to verify.")
        log.info("   Press Ctrl+C to stop.\n")

        # Periodically refresh the metadata characteristic (updates timestamp)
        await self._refresh_loop()

    async def _refresh_loop(self) -> None:
        """
        Every BROADCAST_INTERVAL_SECONDS, update the characteristic value
        and send a BLE notify to any connected centrals.
        """
        char = self.server.get_characteristic(METADATA_CHAR_UUID)
        while not self._stop_event.is_set():
            try:
                await asyncio.sleep(BROADCAST_INTERVAL_SECONDS)
                if self._stop_event.is_set():
                    break

                fresh = self._build_metadata_bytes()
                char.value = fresh
                self.server.update_value(self.bus_uuid, METADATA_CHAR_UUID)
                log.info("📡 Broadcasting: %s", fresh.decode())

            except asyncio.CancelledError:
                break
            except Exception as e:
                log.warning("Refresh error (non-fatal): %s", e)

    async def stop(self) -> None:
        """Gracefully stop the GATT server."""
        self._stop_event.set()
        if self.server:
            await self.server.stop()
            log.info("🛑 Beacon stopped.")


# ---------------------------------------------------------------------------
# Error handler — diagnose common Bluetooth problems
# ---------------------------------------------------------------------------

def _handle_adapter_error(exc: Exception) -> None:
    """
    Parse common Bluetooth errors and print actionable remediation steps.
    """
    msg = str(exc).lower()
    os_name = platform.system()

    log.error("❌ Failed to start BLE server: %s", exc)
    print("\n" + "=" * 60)
    print("TROUBLESHOOTING GUIDE")
    print("=" * 60)

    if "bluetooth" in msg and ("off" in msg or "disabled" in msg or "not available" in msg):
        print("→ Bluetooth appears to be turned OFF.")
        if os_name == "Windows":
            print("  Fix: Settings > Devices > Bluetooth → toggle ON")
        elif os_name == "Darwin":
            print("  Fix: System Preferences > Bluetooth → Turn On")
        else:
            print("  Fix: sudo systemctl start bluetooth")

    elif "permission" in msg or "access" in msg or "unauthorized" in msg:
        print("→ Permission denied accessing the Bluetooth adapter.")
        if os_name == "Windows":
            print("  Fix: Run this terminal as Administrator.")
        elif os_name == "Darwin":
            print("  Fix: System Preferences > Privacy > Bluetooth")
            print("       Add Terminal / Python to allowed apps.")
        else:
            print("  Fix: sudo python ble_beacon.py")
            print("  Or add user to 'bluetooth' group: sudo usermod -aG bluetooth $USER")

    elif "busy" in msg or "resource" in msg:
        print("→ Bluetooth adapter is busy (another app may be using it).")
        print("  Fix: Close other Bluetooth apps, then retry.")
        if os_name == "Linux":
            print("  Or: sudo systemctl restart bluetooth")

    elif "not found" in msg or "no adapter" in msg:
        print("→ No Bluetooth adapter detected.")
        print("  Fix: Plug in a USB Bluetooth dongle (e.g., Edimax BT-8500).")
        if os_name == "Linux":
            print("  Check: hciconfig -a")

    else:
        print("→ Unexpected error. General steps:")
        print("  1. Ensure Bluetooth is enabled")
        print("  2. Try running with elevated privileges (sudo / Admin)")
        print("  3. Update `bless`: pip install --upgrade bless")
        print("  4. Check BlueZ version (Linux): bluetoothctl --version  (need ≥ 5.55)")

    print("=" * 60)
    print("\n💡 TIP: Run `python soft_beacon.py` to simulate without hardware.\n")


# ---------------------------------------------------------------------------
# Signal handling (Ctrl+C)
# ---------------------------------------------------------------------------

def _register_signals(beacon: BusBeacon, loop: asyncio.AbstractEventLoop) -> None:
    """Register SIGINT / SIGTERM for graceful shutdown."""
    if platform.system() == "Windows":
        # Windows doesn't support add_signal_handler; use KeyboardInterrupt instead
        return

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(
            sig,
            lambda: asyncio.ensure_future(beacon.stop(), loop=loop),
        )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="BLE Bus Beacon Simulator — Transit Tracker",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python ble_beacon.py
  python ble_beacon.py --uuid 550e8400-e29b-41d4-a716-446655440000 --line 7 --name "Bus 7"
  python ble_beacon.py --uuid 12345678-1234-5678-1234-56789abc0099 --line 99
        """,
    )
    parser.add_argument(
        "--uuid",
        default=DEFAULT_BUS_UUID,
        help=f"Service UUID to advertise (default: {DEFAULT_BUS_UUID})",
    )
    parser.add_argument(
        "--line",
        default="42",
        help="Bus line number (default: 42)",
    )
    parser.add_argument(
        "--name",
        default=None,
        help="BLE device name visible to scanners (default: 'Bus Line <line>')",
    )
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    bus_name = args.name or f"Bus Line {args.line}"
    beacon = BusBeacon(
        bus_uuid=args.uuid,
        bus_name=bus_name,
        bus_line=args.line,
    )

    loop = asyncio.get_event_loop()
    _register_signals(beacon, loop)

    try:
        await beacon.start()
    except KeyboardInterrupt:
        log.info("KeyboardInterrupt received.")
    finally:
        await beacon.stop()


if __name__ == "__main__":
    # -----------------------------------------------------------------------
    # HOW TO RUN:
    #   python ble_beacon.py
    #
    # HOW TO START UVICORN (the transit tracker backend):
    #   uvicorn main:app --reload --host 0.0.0.0 --port 8000
    # -----------------------------------------------------------------------
    asyncio.run(main())
