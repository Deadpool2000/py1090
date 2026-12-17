# Py1090 — Open-Source Python ADS-B Receiver & RTL-SDR Flight Tracker

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/)

**Py1090** is an open-source **Python 1090 MHz ADS-B & Mode-S receiver, airplane tracker, and live tactical radar map** built for **RTL-SDR (RTL2832U / R820T2)** software-defined radio dongles, IQ captures, and Mode-S network feeds on **Linux and Raspberry Pi** — with **zero API keys required**.

Monitor real-time air traffic in your browser with a **military-style PPI radar Web UI** (live street/dark/satellite maps, aircraft markers, altitude-colored flight paths, and Flightradar-style aircraft/route details) or directly in your terminal using a **Rich Tactical TUI**.

---

## Key Features

### Software-Defined Radio (RTL-SDR) & RF Signal Processing
- **Direct RTL-SDR Hardware Acquisition**: Native `ctypes` interface to `librtlsdr` (`librtlsdr.so.2` / `.so.0`) for RTL2832U / R820T / R820T2 / E4000 receivers (`49.6 dB` default gain, `-10` auto-gain, digital AGC, PPM correction), plus `rtl_sdr` CLI fallback.
- **IQ File Playback**: Replay recorded `UC8`, `SC16`, and `SC16Q11` IQ files or `stdin` (`-`) with real-time `--throttle` support.
- **Fast 1090 MHz Mode-S & Mode-A/C Demodulator**: 65K precomputed magnitude LUT, `8 µs` Mode-S preamble detector, Manchester PPM bit slicer, DC offset removal (`--dcfilter`), RSSI/SNR estimation, and optional NumPy acceleration at `2.0 MSPS` or `2.4 MSPS`.

### Mode-S / ADS-B Decoding & Zero-Config Aircraft Tracking
- **CRC-24 Validation & Error Repair**: Syndrome-based 1-bit (and optional 2-bit) error correction on `DF11/17/18` frames plus ICAO address recovery on `DF0/4/5/16/20/21`.
- **Full ADS-B / Mode-S / Comm-B Protocol Support**: Decodes callsigns & emitter categories (`TC 1–4`), surface & airborne positions (`TC 5–18`, `TC 20–22`), groundspeed, track & vertical rate (`TC 19`), squawk & emergency alerts (`TC 28`), MCP/FCU target altitude, QNH & autopilot modes (`TC 29`), operational status (`TC 31`), and `DF20/21` Comm-B BDS registers.
- **Automatic Position Detection (No `--lat` / `--lon` Needed)**: Global Odd+Even **CPR** decodes exact WGS84 coordinates anywhere on Earth automatically, inferring the airspace centroid so all flights detected on your device appear immediately on the radar map.
- **Airspace Safety & Tactical Analytics**: Live Closest Point of Approach (**CPA**) separation conflict alerts, `7500/7600/7700` emergency squawk alarms, ICAO country/military identification, and 36-sector azimuthal RF range coverage.

### Live Military Radar Web UI (`--web`)
- **Multi-Layer Live Aircraft Tracking Maps**: Built-in Web Mercator renderer supporting **Dark Tactical** (keyless OpenStreetMap dark mode), **Street / Topo** (OpenStreetMap), **Satellite** (Esri World Imagery), and **Radar Only** offline mode — overlaid with a **60 FPS** rotating radar sweep beam and phosphor persistence.
- **Rotated Aircraft Markers & Flight Path Drawing**: Distinct vector silhouettes (commercial jetliner, military fighter, rotorcraft, emergency diamond), 600-point altitude-colored flight trails, 3-minute predicted vectors, and an interactive **`DRAW PATH`** multi-waypoint bearing/range ruler.
- **Flightradar-Style Aircraft & Route Dossier**: Offline airline, ICAO aircraft model (`B738`, `A20N`, `A359`, etc.), tail registration, and flight phase (`CRUISE`, `CLIMBING`, `FINAL APPROACH`), plus one-click or automatic (`--online-lookup`) origin/destination route (`ORIGIN ✈ DEST`), operator, and aircraft photo lookup via keyless public APIs.
- **Customizable Tactical Workspace**: 4 radar phosphor themes (`Phosphor Green`, `AEGIS Cyan`, `NORAD Amber`, `Night Stealth`), **Minimize (`—`) / Maximize (`⛶`) / Reset Layout** on every panel, Web Audio radar blips & emergency chimes, DF packet spectrum, and live packet console over WebSockets (`/ws`) with HTTP fallback.

### Terminal Radar TUI (`--interactive`) & Standard Aviation Feeds
- **Terminal Flight Tracker**: Rich split-screen ASCII PPI radar scope + live sortable aircraft table (`--tui-mode tactical`) or classic tabular view (`--tui-mode classic`).
- **Standard TCP & JSON Streams**: Raw AVR (`30001/30002`), BaseStation SBS-1 (`30003`), Beast binary (`30004/30104/30005`), atomic `--write-json` (`aircraft.json`, `receiver.json`, `stats.json`), and HTTP REST (`/api/snapshot`, `/data/aircraft.json`, `/api/enrich/<icao>`).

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
RTL-SDR (librtlsdr / rtl_sdr) ─┐
IQ File (UC8 / SC16 / SC16Q11)─┴─▶ ModeSDemodulator (8µs Preamble + PPM)
                                            │
                                            ▼
Network Feeds (AVR 30001 / Beast 30004) ─▶ Mode-S Decoder (CRC-24 + DF0..21 + TC1..31)
                                            │
                                            ▼
                                     AircraftTracker (Global CPR + Auto-Center + CPA)
                                      ├──▶ Military Radar Web UI + /ws + /data/aircraft.json
                                      ├──▶ Rich Tactical Terminal UI (--interactive)
                                      ├──▶ TCP Hub (30002 AVR / 30003 SBS / 30005 Beast)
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

## Quick Start

### 1. Run Directly with an RTL-SDR Dongle (No `--lat`/`--lon` Required)
Ensure `librtlsdr` / `rtl-sdr` is installed on Linux (`sudo apt install rtl-sdr librtlsdr2`) and run from the repository root using `./py1090`:

```bash
# Start Military Radar Web UI (auto-selects free port 8080..8099, auto-detects all flights)
./py1090 --web

# Tactical Terminal Radar TUI (terminal-only by default)
./py1090 --interactive

# Classic tabular terminal view
./py1090 --interactive --tui-mode classic

# Run Tactical Terminal TUI + Web UI + Mode-S TCP networking (30001–30005) together
./py1090 --interactive --web --net

# Optionally provide receiver coordinates or auto-gain (-10):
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
- **Terminal TUI (`--interactive`)**: `0.25 s` (`4 Hz`)
- **Military Radar Web UI (`/ws`)**: `0.5 s` (`2 Hz`) WebSocket snapshot push + `60 FPS` Canvas rendering
- **Static JSON (`--write-json`)**: `1.0 s` default (configurable via `--write-json-every`)

### 4. Installation (Optional Editable Install)
```bash
pip install -e ".[dsp,dev]"
py1090 --help
```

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

---

## License

Released under the [GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0-or-later`). Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).
