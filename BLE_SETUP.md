# BLE Beacon Simulator — Setup Guide

## Two Modes

| Mode | File | Needs Bluetooth? | Best For |
|---|---|---|---|
| **Software Simulator** | `soft_beacon.py` | ❌ No | Fastest way to test the full stack |
| **Real BLE Beacon** | `ble_beacon.py` | ✅ Yes | Testing with actual phones / nRF Connect |

---

## Quick Start (No Hardware Needed)

```bash
# Terminal 1 — run the API server
uvicorn main:app --reload --port 8000

# Terminal 2 — run the software simulator
pip install httpx
python soft_beacon.py --passengers 5 --buses 2
```

Open http://localhost:8000/docs and call `GET /api/bus/{beacon_uuid}/status` to see live data.

---

## Real BLE Beacon Setup

### All Platforms — Common Step

```bash
pip install bless
```

---

### 🪟 Windows 10 / 11

**Requirements**
- Windows 10 version **1809 (Build 17763)** or later
- A Bluetooth **4.0+ LE** adapter (most modern laptops have one)

**Verify adapter**
```powershell
# In PowerShell
Get-PnpDevice -Class Bluetooth | Select-Object Status, FriendlyName
```

**Run the beacon**
```powershell
# Must be in an Administrator PowerShell or Windows Terminal (Admin)
python ble_beacon.py
```

**Troubleshooting**
| Symptom | Fix |
|---|---|
| `Access denied` | Right-click Terminal → "Run as Administrator" |
| `Bluetooth is not available` | Settings → System → Bluetooth & devices → toggle ON |
| Adapter not detected | Device Manager → Bluetooth → Update driver |

---

### 🍎 macOS (Monterey 12+)

**Requirements**
- macOS **12 Monterey** or later (CoreBluetooth framework)
- Built-in Bluetooth — no extra install needed

**Grant Bluetooth permission**
```
System Preferences → Privacy & Security → Bluetooth
→ Add Terminal.app (or your IDE)
```

**Run the beacon**
```bash
python ble_beacon.py
```

**Troubleshooting**
| Symptom | Fix |
|---|---|
| `[NSBluetoothAlways]` error | Add Privacy - Bluetooth Always Usage Description in app Info.plist (handled by bless) |
| Adapter busy | Quit other BT apps (Handoff, AirDrop); retry |
| `CoreBluetooth: unsupported` | macOS < 12 — upgrade or use soft_beacon.py |

---

### 🐧 Linux / Raspberry Pi

**Requirements**
- BlueZ **≥ 5.55** (check: `bluetoothctl --version`)
- Python 3.9+
- D-Bus running

**Install system dependencies**

```bash
# Debian / Ubuntu / Raspberry Pi OS
sudo apt-get update
sudo apt-get install -y \
    bluez \
    bluez-tools \
    libglib2.0-dev \
    python3-dbus \
    dbus

# Fedora / RHEL
sudo dnf install bluez bluez-tools dbus-devel python3-dbus

# Arch Linux
sudo pacman -S bluez bluez-utils python-dbus
```

**Enable and start Bluetooth**
```bash
sudo systemctl enable bluetooth
sudo systemctl start bluetooth
sudo hciconfig hci0 up        # bring adapter up
hciconfig -a                  # verify: should show "UP RUNNING"
```

**Install Python dependencies**
```bash
pip install bless dbus-python
```

**Run (Linux requires sudo for raw HCI access)**
```bash
sudo python ble_beacon.py

# OR add your user to the bluetooth group (no sudo needed after reboot)
sudo usermod -aG bluetooth $USER
sudo reboot
python ble_beacon.py
```

**Raspberry Pi specific**
```bash
# Ensure BT service is not blocked
sudo rfkill list
sudo rfkill unblock bluetooth

# If using Pi Zero W / Pi 3 / Pi 4 — built-in BT is supported
# External USB dongle: plug in, then check with hciconfig -a
```

**Troubleshooting**
| Symptom | Fix |
|---|---|
| `org.bluez.Error.NotPermitted` | Run with `sudo` or add user to `bluetooth` group |
| `org.freedesktop.DBus.Error.ServiceUnknown` | `sudo systemctl start bluetooth` |
| BlueZ version too old | `sudo apt-get upgrade bluez` |
| `hci0 not found` | Adapter disconnected; re-plug USB dongle or `sudo hciconfig hci0 up` |

---

## Verifying the Beacon is Broadcasting

Install **nRF Connect** (iOS / Android) or **LightBlue** on your phone:

1. Open the app → Scan for devices
2. Look for **"Bus Line 42"** in the device list
3. Tap it → you should see the service UUID `12345678-1234-5678-1234-56789abc0042`
4. Tap the characteristic → read it → it returns `Line:42|Time:HH:MM:SS`

---

## Custom UUID for Your Bus Fleet

Generate UUIDs at https://www.uuidgenerator.net/ and run:

```bash
# Bus Line 7
python ble_beacon.py --uuid 550e8400-e29b-41d4-a716-446655440007 --line 7

# Bus Line 99
python ble_beacon.py --uuid 550e8400-e29b-41d4-a716-446655440099 --line 99 --name "Express 99"
```

Register the same UUIDs in your passenger app so it posts the correct `beacon_uuid` to `POST /api/location`.

---

## Architecture Overview

```
[Bus has BLE beacon running ble_beacon.py]
         │
         │  broadcasts UUID "12345678-...-0042"
         ▼
[Passenger's phone detects beacon via BLE scan]
         │
         │  POST /api/location  { beacon_uuid, lat, lon, rssi, ... }
         ▼
[FastAPI server (main.py / router.py)]
         │
         │  stores ping in memory (store.py)
         ▼
[Transit authority queries GET /api/bus/{uuid}/status]
         │
         └──► { estimated_passengers: 7, lat: 12.97, lon: 77.59, quality: "Good" }
```

---

## Dependencies Summary

| Package | Purpose | Required For |
|---|---|---|
| `bless` | BLE GATT peripheral server | `ble_beacon.py` (real hardware) |
| `httpx` | Async HTTP client | `soft_beacon.py` (software sim) |
| `fastapi` | Web framework | API server |
| `uvicorn` | ASGI server | API server |
| `pydantic` | Data validation | API server |
| `dbus-python` | BlueZ D-Bus bridge | Linux/Pi only |
