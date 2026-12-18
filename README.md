# Py1090 - Open-Source Python ADS-B & AIS Radar Tracker (RTL-SDR)

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/)

<p align="center">
  <img src="src/media/main.png" alt="Py1090 Military Tactical Radar Web UI showing live RTL-SDR ADS-B flight tracking, AEGIS Cyan theme, flight trails, and SDR device telemetry" width="900">
</p>

**Py1090** is an open-source **Python 1090 MHz ADS-B flight tracker & 162 MHz AIS ship tracker** with a **live military tactical radar map** built for **RTL-SDR (RTL2832U / R820T2)** software-defined radio dongles, IQ captures, and Mode-S/NMEA network feeds on **Linux and Raspberry Pi** — with **zero API keys required**.

Monitor real-time **air and sea traffic** in your browser with a **military-style PPI radar Web UI** (live dark/street/satellite maps, aircraft & vessel markers, altitude-colored flight trails, Flightradar-style aircraft/route dossiers, and live SDR hardware telemetry) or directly in your terminal using a **Rich Tactical TUI**.

---

## Key Features

### Software-Defined Radio (RTL-SDR) & RF Signal Processing
- **Direct RTL-SDR Hardware Acquisition**: Native `ctypes` interface to `librtlsdr` (`librtlsdr.so.2` / `.so.0`) for RTL2832U / R820T / R820T2 / E4000 receivers (`49.6 dB` default gain, `-10` auto-gain, digital AGC, PPM correction), plus `rtl_sdr` CLI fallback.
- **IQ File Playback**: Replay recorded `UC8`, `SC16`, and `SC16Q11` IQ files or `stdin` (`-`) with real-time `--throttle` support.
- **Fast 1090 MHz Mode-S & Mode-A/C Demodulator**: 65K precomputed magnitude LUT, `8 µs` Mode-S preamble detector, Manchester PPM bit slicer, DC offset removal (`--dcfilter`), RSSI/SNR estimation, and optional NumPy acceleration at `2.0 MSPS` or `2.4 MSPS`.
- **Dual-Channel 162 MHz AIS Maritime Demodulator (`--mode sea` / `--mode both`)**: Simultaneously receives AIS Channel A (`161.975 MHz`) and Channel B (`162.025 MHz`) from a single `162.000 MHz` IQ stream (`288 kSPS` or `960 kSPS`) with quadrature FM discrimination, 5-phase symbol recovery, NRZI decoding, HDLC bit-unstuffing, and CRC-16-CCITT (X.25) verification.
- **RTL-SDR Hardware Diagnostics & Auto-Reconnect (`--device-status`)**: Built-in hardware & driver probe verifies `librtlsdr`, enumerates USB devices, tests tuner gain & live IQ streaming, detects conflicting Linux DVB kernel drivers (`dvb_usb_rtl28xxu`, `rtl2832_sdr`, `rtl2832`), and automatically recovers/reconnects if a USB dongle drops mid-session.

### Mode-S / ADS-B & Maritime AIS Decoding
- **Separate or Combined Tracking (`--mode air | sea | both`)**: Track flights only (`air`), ships/boats only (`sea`), or **both together** (`both` — uses two RTL-SDR dongles in parallel when connected, or automatically time-hops between `1090 MHz` and `162 MHz` on a single dongle).
- **CRC-24 Validation & Error Repair**: Syndrome-based 1-bit (and optional 2-bit) error correction on `DF11/17/18` frames plus ICAO address recovery on `DF0/4/5/16/20/21`.
- **Full ADS-B / Mode-S / Comm-B Protocol Support**: Decodes callsigns & emitter categories (`TC 1–4`), surface & airborne positions (`TC 5–18`, `TC 20–22`), groundspeed, track & vertical rate (`TC 19`), squawk & emergency alerts (`TC 28`), MCP/FCU target altitude, QNH & autopilot modes (`TC 29`), operational status (`TC 31`), and `DF20/21` Comm-B BDS registers.
- **Full AIS Maritime Support**: Decodes ITU-R M.1371 Messages `1, 2, 3, 4, 5, 18, 19, 21, 24` and NMEA `!AIVDM` sentences (MMSI, vessel name, IMO, callsign, ship type, nav status, destination, dimensions, draught, SOG, COG, and heading).
- **Automatic Position Detection (No `--lat` / `--lon` Needed)**: Global Odd+Even **CPR** decodes exact WGS84 coordinates anywhere on Earth automatically, inferring the airspace centroid so all flights detected on your device appear immediately on the radar map.
- **Airspace Safety & Tactical Analytics**: Live Closest Point of Approach (**CPA**) separation conflict alerts, `7500/7600/7700` emergency squawk alarms, ICAO country/military identification, and 36-sector azimuthal RF range coverage.

### Live Military Radar Web UI (`--web`)
- **In-UI Live Receiver Mode Switcher (`✈ AIR` / `⛴ SEA` / `◈ BOTH`)**: Switch live RTL-SDR tracking between flights (`1090 MHz`), ships/boats (`162 MHz AIS`), or both directly inside the Web UI top bar — no CLI flags or restart required.
- **Live SDR Hardware Telemetry HUD**: Top-bar **SDR DEVICE** status indicator (`ONLINE` IQ throughput in `MB/s`, `RETRY`, or `ERROR`), `/api/device` JSON endpoint, and **SDR DEVICE & INTEGRITY** drawer readout (tuned frequency, sample rate, gain, DVB conflict checks, and error diagnostics).
- **Multi-Layer Live Air & Sea Maps**: Built-in Web Mercator renderer supporting **Dark Tactical** (`MAP: DARK`), **Street / Topo** (`MAP: STREET`), **Satellite** (`MAP: SAT`), and **Radar Only** (`MAP: NONE`) offline mode — overlaid with a **60 FPS** rotating radar sweep beam and phosphor persistence.
- **Rotated Aircraft & Vessel Markers + Path Drawing**: Distinct vector silhouettes (commercial jetliner, military fighter, rotorcraft, maritime vessels, emergency diamond), 600-point altitude-colored flight trails, 3-minute predicted vectors, chip filters (`ALL / FLIGHTS / SHIPS / MIL / EMERG`), and an interactive **`RULER`** multi-waypoint bearing/range measurement tool.
- **Flightradar-Style Aircraft & Maritime Dossier**: Offline airline, ICAO aircraft model (`B738`, `A20N`, `A359`, etc.), tail registration, and flight phase (`CRUISE`, `CLIMBING`, `FINAL APPROACH`), plus one-click or automatic (`--online-lookup`) route/photo enrichment, and full AIS vessel specs (`MMSI`, `IMO`, ship type, nav status, destination, length × beam, draught, `SOG`, `COG`).
- **Aligned Tactical Workspace**: Dedicated radar toolbar header bar, 4 phosphor themes (`Phosphor Green`, `AEGIS Cyan`, `NORAD Amber`, `Night Stealth`), **Minimize (`—`) / Maximize (`⛶`) / Reset Layout** on every panel, Web Audio radar blips & emergency chimes, DF packet spectrum, and live packet console over WebSockets (`/ws`) with HTTP fallback.

### Terminal Radar TUI (`--interactive`) & Standard Aviation Feeds
- **Live Interactive Terminal Radar & Hotkeys**: Rich split-screen ASCII PPI radar scope + live sortable flight & ship table (`--tui-mode tactical`) or classic tabular view (`--tui-mode classic`), with live single-key controls (no Enter required): **`1`/`A`** (AIR), **`2`/`S`** (SEA), **`3`/`B`** (BOTH), **`T`** (toggle view), **`Q`** (quit), plus a live header/footer **SDR device health** badge.
- **Standard TCP & JSON Streams**: Raw AVR (`30001/30002`), BaseStation SBS-1 (`30003`), Beast binary (`30004/30104/30005`), AIS NMEA `!AIVDM` (`10110`), atomic `--write-json` (`aircraft.json`, `receiver.json`, `stats.json`), and HTTP REST (`/api/snapshot`, `/api/device`, `/api/mode`, `/data/aircraft.json`, `/api/enrich/<icao>`).

---

## Live Radar & Map Screenshots

| Dark Tactical Aircraft Map (`MAP: DARK TACTICAL`) | Street & Topo Flight Map (`MAP: STREET / TOPO`) |
| :---: | :---: |
| ![Python RTL-SDR ADS-B live flight tracker dark tactical radar map](src/media/1.png) | ![OpenStreetMap live aircraft tracking markers flight path and waypoint ruler](src/media/2.png) |
| Keyless dark tactical map with live altitude-colored flight paths, rotating radar sweep, and route dossier (`HYD ✈ JED`). | OpenStreetMap street/topo underlay with rotated aircraft markers, trails, and multi-leg path ruler. |

| Satellite Air Traffic View (`MAP: SATELLITE`) | Offline Military Radar Scope (`MAP: RADAR ONLY`) |
| :---: | :---: |
| ![Esri satellite imagery ADS-B airplane tracker showing registration and aircraft model](src/media/3.png) | ![Offline CRT phosphor military radar PPI scope for 1090 MHz ADS-B tracking](src/media/4.png) |
| Satellite imagery view showing tail registration, aircraft model (`A20N`), vertical phase, and route (`UDR ✈ BOM`). | Pure offline CRT/PPI phosphor radar scope with concentric range rings, azimuth rose, and RF polar envelope. |

---

## Architecture Overview

```
RTL-SDR (librtlsdr / rtl_sdr) ─┬─▶ ModeSDemodulator (1090 MHz: 8µs Preamble + PPM)
IQ File (UC8 / SC16 / SC16Q11)─┼─▶ DualChannelAISDemodulator (162 MHz Ch A/B GMSK)
Device Diagnostics (--device-status)
                               │
                               ▼
Network Feeds (AVR / Beast / !AIVDM) ─▶ Mode-S & AIS Decoders (CRC-24 / CRC-16)
                               │
                               ▼
                        AircraftTracker (Global CPR + AIS + Auto-Center + CPA)
                         ├──▶ Military Radar Web UI + /ws + /api/device + /api/mode
                         ├──▶ Rich Tactical Terminal UI (1/A AIR · 2/S SEA · 3/B BOTH)
                         ├──▶ TCP Hub (30002 AVR / 30003 SBS / 30005 Beast / 10110 AIS)
                         └──▶ Atomic JSON Writer (--write-json)
```

---

## Hardware & Software Requirements

### Hardware
- **SDR Receiver**: RTL-SDR USB dongle based on **RTL2832U** with **R820T / R820T2** (or E4000) tuner capable of tuning **1090 MHz** at `2.0 MSPS` (recommended) or `2.4 MSPS`.
- **Antenna**: **1090 MHz** ADS-B antenna (telescopic whip, collinear, or spider/ground-plane antenna) with SMA/MCX connector matching your dongle; outdoor / window line-of-sight placement greatly improves range.
- **Optional RF Enhancements**: 1090 MHz bandpass SAW filter + Low-Noise Amplifier (LNA) or bias-tee for weak/long-range signals.
- **Host Machine**: Linux PC, laptop, or SBC (e.g., x86_64 or Raspberry Pi) with a **USB 2.0/3.0** port and Python 3.11+. *(No RTL-SDR dongle is needed if replaying recorded IQ files via `--ifile` or ingesting AVR/Beast feeds via `--net-only`.)*

### System & Python Dependencies
- **RTL-SDR Driver Library**: `librtlsdr` / `rtl-sdr` (e.g. `sudo apt install rtl-sdr librtlsdr2` on Debian/Ubuntu) and USB udev permissions for non-root access (`0bda:2832` / `0bda:2838`).
- **Python**: `Python >= 3.11`, `rich >= 13.0`, `websockets >= 10.4` (optional `numpy >= 1.24` for accelerated DSP).

---

## Installation

### 1. System Dependencies (Debian / Ubuntu / Raspberry Pi OS)
```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip rtl-sdr librtlsdr2
```

*(If you see **`usb_open error -3`** permission denied, install RTL-SDR udev rules, reload, and replug your dongle:)*
```bash
printf 'SUBSYSTEM=="usb", ATTRS{idVendor}=="0bda", ATTRS{idProduct}=="2838", GROUP="plugdev", MODE="0666"\nSUBSYSTEM=="usb", ATTRS{idVendor}=="0bda", ATTRS{idProduct}=="2832", GROUP="plugdev", MODE="0666"\n' | sudo tee /etc/udev/rules.d/20-rtlsdr.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -aG plugdev "$USER"
```

### 2. Clone the Repository, Create a Virtual Environment & Install
```bash
# Clone the repository and move into the project directory
git clone https://github.com/Deadpool2000/py1090.git
cd py1090

# Create and activate a Python virtual environment
python3 -m venv .venv
source .venv/bin/activate

# Install Py1090 and required dependencies (rich, websockets, numpy)
pip install --upgrade pip
pip install -e ".[dsp]"
```

> **Note:** Always activate your virtual environment (`source .venv/bin/activate`) before running `py1090` or `./py1090` in a new terminal (or run `.venv/bin/py1090 --web` directly).

### 3. Verify Installation & Hardware
```bash
py1090 --help
py1090 --device-status
```

---

## Quick Start

### 1. Run Directly with an RTL-SDR Dongle (No `--lat`/`--lon` Required)
With your `.venv` activated (or using `./py1090` directly from the repository root):

```bash
# Start the Military Radar Web UI (switch ✈ AIR / ⛴ SEA / ◈ BOTH right inside the Web UI)
./py1090 --web

# Start Terminal Radar TUI (press 1/A=AIR, 2/S=SEA, 3/B=BOTH, T=View, Q=Quit live!)
./py1090 --interactive

# Classic tabular terminal view
./py1090 --interactive --tui-mode classic

# Run Terminal TUI + Web UI + Mode-S/AIS TCP networking together
./py1090 --interactive --web --net

# Check RTL-SDR USB dongle health, driver conflicts & IQ streaming status
./py1090 --device-status

# Optional: pass site coordinates or auto-gain (-10):
./py1090 --lat 28.5562 --lon 77.1000 --gain -10 --web --web-port 8090
```

*(Note: `--interactive` runs in terminal-only mode unless `--web` is also passed. If `--web-port` is not specified and `8080` is occupied, Py1090 automatically falls back to `8081..8099`.)*

### 2. IQ File Playback & Networking
```bash
./py1090 --ifile capture.bin --iformat UC8 --throttle --net --web
```

### 3. Live Refresh & Latency
- **RF IQ Buffer**: ~65.5 ms (`262,144` bytes @ `2.0 MSPS`)
- **TCP (`30002/30003/30005`) & `--raw`**: Immediate per decoded frame
- **Terminal TUI (`--interactive`)**: `0.12 s` refresh poll (`6 FPS` Rich Live display) + instant keystroke switching
- **Military Radar Web UI (`/ws`)**: `0.5 s` (`2 Hz`) WebSocket snapshot push + `60 FPS` Canvas rendering + `GET /api/device` live health
- **Static JSON (`--write-json`)**: `1.0 s` default (configurable via `--write-json-every`)

---

## Running Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
# or with pytest:
pytest
```

---

## Frequently Asked Questions (FAQ)

### Do I need an API key to run Py1090 or view maps?
No. Core RTL-SDR reception, Mode-S/ADS-B decoding, offline aircraft tables, the Terminal TUI, and `MAP: RADAR ONLY` work 100% locally without internet. Live map layers (`OpenStreetMap`, `Esri Satellite`) and optional `FR24 LOOKUP` route/photo enrichment use keyless public endpoints.

### Do I need to enter `--lat` and `--lon`?
No. Global Odd+Even CPR decoding automatically determines exact aircraft coordinates anywhere in the world and centers the radar scope on detected air traffic. Passing `--lat` and `--lon` is optional if you want fixed range/bearing from your exact antenna location.

### Does it run on Linux and Raspberry Pi?
Yes. Py1090 runs on any Linux host or single-board computer (such as Raspberry Pi) with Python 3.11+ and `librtlsdr` / `rtl-sdr` installed. Installing `numpy` (`pip install -e ".[dsp]"`) further accelerates IQ demodulation on low-power ARM boards.

### Can I track ships & boats too, or troubleshoot my RTL-SDR dongle?
Yes. The same RTL-SDR dongle supports VHF maritime **AIS** (`161.975 / 162.025 MHz`) — switch live between **AIR**, **SEA**, and **BOTH** inside the Web UI or Terminal TUI (`1`/`2`/`3`), or connect two dongles for simultaneous dual-band reception. Note that `1090 MHz` flights lock faster in continuous **AIR** mode (no hopping gap). To verify your dongle and check for Linux DVB driver conflicts (`dvb_usb_rtl28xxu`), run `./py1090 --device-status`.

---

## License

Released under the [GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0-or-later`). Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).
