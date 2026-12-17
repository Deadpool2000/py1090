"""Configuration and CLI argument parser for Py1090."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import tomllib
from typing import Any


def _parse_ports(value: str | list[int] | int) -> list[int]:
    if isinstance(value, list):
        return [int(p) for p in value if int(p) > 0]
    if isinstance(value, int):
        return [value] if value > 0 else []
    ports: list[int] = []
    for part in str(value).split(","):
        part = part.strip()
        if not part:
            continue
        p = int(part)
        if p > 0:
            ports.append(p)
    return ports


@dataclass
class Config:
    """Runtime configuration for Py1090."""

    # SDR / Input settings
    mode: str = "air"  # air | sea | both
    device_status: bool = False
    device_index: int = 0
    gain: float = 49.6  # max tuner gain by default (use -10 for auto-gain)
    enable_agc: bool = False
    freq: int = 1_090_000_000
    sample_rate: int = 2_000_000
    ppm: int = 0
    sdr_backend: str = "auto"  # auto | ctypes | subprocess
    dcfilter: bool = False

    # AIS Maritime (161.975 / 162.025 MHz) settings
    ais_device_index: int | None = None
    ais_freq: int = 162_000_000
    ais_sample_rate: int = 288_000
    ais_gain: float | None = None
    ais_ppm: int | None = None
    ais_ifile: str | None = None
    ais_ttl: float = 300.0
    hop_sec: float = 5.0

    # File playback
    ifile: str | None = None
    iformat: str = "UC8"  # UC8 | SC16 | SC16Q11
    throttle: bool = False

    # Site / Reference coordinates (optional; auto-detected from airspace if omitted)
    site_name: str = "PY1090 COMMAND"
    lat: float | None = None
    lon: float | None = None
    max_range_nm: float = 300.0

    # Decoder flags
    fix_crc: bool = True
    fix_two_bits: bool = False
    no_crc_check: bool = False
    modeac: bool = False
    metric: bool = False
    gnss: bool = False
    onlyaddr: bool = False
    show_only: str | None = None
    debug: str = ""

    # Output / Interactive / TUI
    interactive: bool = False
    tui_mode: str = "tactical"  # tactical | classic
    interactive_rows: int = 25
    interactive_ttl: float = 60.0
    interactive_rtl1090: bool = False
    raw: bool = False
    mlat: bool = False
    quiet: bool = False
    stats: bool = False
    stats_every: float = 0.0

    # Network server
    net: bool = False
    net_only: bool = False
    net_bind_address: str = "0.0.0.0"
    net_ri_ports: list[int] = field(default_factory=lambda: [30001])
    net_ro_ports: list[int] = field(default_factory=lambda: [30002])
    net_sbs_ports: list[int] = field(default_factory=lambda: [30003])
    net_bi_ports: list[int] = field(default_factory=lambda: [30004, 30104])
    net_bo_ports: list[int] = field(default_factory=lambda: [30005])
    net_ais_ports: list[int] = field(default_factory=lambda: [10110])
    net_heartbeat: float = 60.0
    net_verbatim: bool = False
    forward_mlat: bool = False

    # JSON output directory
    write_json: str | None = None
    write_json_every: float = 1.0
    json_location_accuracy: int = 2

    # Web GUI (Military Radar)
    web: bool | None = None
    web_host: str | None = None
    web_port: int = 8080
    web_port_explicit: bool = False
    html_dir: str | None = None

    # Tactical analytics & enrichment
    cpa_horiz_nm: float = 5.0
    cpa_vert_ft: float = 1000.0
    aircraft_db: str | None = None
    online_lookup: bool = False

    def resolved_web_host(self) -> str:
        return self.web_host or self.net_bind_address or "0.0.0.0"

    def has_site_location(self) -> bool:
        return self.lat is not None and self.lon is not None


def _apply_toml(cfg: Config, data: dict[str, Any]) -> None:
    rx = data.get("receiver", {})
    site = data.get("site", {})
    dec = data.get("decoder", {})
    net = data.get("network", {})
    web = data.get("web", {})
    tui = data.get("tui", {})
    tac = data.get("tactical", {})

    mapping = {
        "device_index": rx.get("device_index"),
        "gain": rx.get("gain"),
        "enable_agc": rx.get("enable_agc"),
        "freq": rx.get("freq"),
        "sample_rate": rx.get("sample_rate"),
        "ppm": rx.get("ppm"),
        "sdr_backend": rx.get("sdr_backend"),
        "dcfilter": rx.get("dcfilter"),
        "site_name": site.get("name"),
        "lat": site.get("lat"),
        "lon": site.get("lon"),
        "max_range_nm": site.get("max_range_nm"),
        "fix_crc": dec.get("fix_crc"),
        "fix_two_bits": dec.get("fix_two_bits"),
        "no_crc_check": dec.get("no_crc_check"),
        "modeac": dec.get("modeac"),
        "metric": dec.get("metric"),
        "gnss": dec.get("gnss"),
        "net": net.get("enabled"),
        "net_bind_address": net.get("bind_address"),
        "net_heartbeat": net.get("heartbeat_sec"),
        "net_verbatim": net.get("verbatim"),
        "forward_mlat": net.get("forward_mlat"),
        "web": web.get("enabled"),
        "web_port": web.get("port"),
        "web_host": web.get("host"),
        "interactive": tui.get("interactive"),
        "tui_mode": tui.get("mode"),
        "interactive_rows": tui.get("rows"),
        "interactive_ttl": tui.get("ttl_sec"),
        "cpa_horiz_nm": tac.get("cpa_horiz_nm"),
        "cpa_vert_ft": tac.get("cpa_vert_ft"),
    }
    for attr, val in mapping.items():
        if val is not None:
            setattr(cfg, attr, val)

    for key, attr in [
        ("raw_in_ports", "net_ri_ports"),
        ("raw_out_ports", "net_ro_ports"),
        ("sbs_out_ports", "net_sbs_ports"),
        ("beast_in_ports", "net_bi_ports"),
        ("beast_out_ports", "net_bo_ports"),
    ]:
        if key in net and net[key] is not None:
            setattr(cfg, attr, _parse_ports(net[key]))


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="py1090",
        description=(
            "Py1090 — Open-source Python 1090 MHz Mode-S / ADS-B receiver & tactical radar"
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    parser.add_argument("--config", type=str, help="Path to TOML configuration file")

    # Hardware / Input
    rx = parser.add_argument_group("SDR & Input Options")
    rx.add_argument(
        "--mode",
        choices=["air", "sea", "both", "flight", "flights", "ship", "ships", "ais", "all"],
        help="Tracking mode: air (1090MHz flights), sea (162MHz ships/AIS), or both",
    )
    rx.add_argument(
        "--device-status",
        "--check-device",
        dest="device_status",
        action="store_true",
        help="Probe RTL-SDR USB hardware, driver conflicts, and IQ streaming health then exit",
    )
    rx.add_argument("--device-index", type=int, help="Select RTL-SDR device index")
    rx.add_argument("--ais-device-index", type=int, help="Select dedicated RTL-SDR index for AIS (used in --mode sea/both)")
    rx.add_argument("--gain", type=float, help="Set tuner gain in dB (-10 for auto-gain)")
    rx.add_argument("--ais-gain", type=float, help="Set AIS tuner gain in dB (defaults to --gain)")
    rx.add_argument("--enable-agc", action="store_true", help="Enable RTL2832 digital AGC")
    rx.add_argument("--freq", type=int, help="Center frequency in Hz")
    rx.add_argument("--ais-freq", type=int, help="AIS center frequency in Hz (default 162000000)")
    rx.add_argument("--sample-rate", type=int, choices=[2000000, 2400000], help="IQ sample rate (Hz)")
    rx.add_argument("--ais-sample-rate", type=int, choices=[288000, 960000], help="AIS IQ sample rate (Hz)")
    rx.add_argument("--ppm", type=int, help="Frequency correction in PPM")
    rx.add_argument("--ais-ppm", type=int, help="AIS frequency correction in PPM")
    rx.add_argument("--hop-sec", type=float, help="Time-share dwell seconds per band when --mode both uses 1 dongle")
    rx.add_argument("--sdr-backend", choices=["auto", "ctypes", "subprocess"], help="RTL-SDR acquisition backend")
    rx.add_argument("--dcfilter", action="store_true", help="Apply DC offset removal filter")
    rx.add_argument("--ifile", type=str, help="Read IQ samples from file (or '-' for stdin)")
    rx.add_argument("--ais-ifile", type=str, help="Read AIS IQ or !AIVDM NMEA file")
    rx.add_argument("--iformat", choices=["UC8", "SC16", "SC16Q11"], help="Input IQ sample format")
    rx.add_argument("--throttle", action="store_true", help="Play back file in real time")

    # Site & Decoder
    dec = parser.add_argument_group("Site & Decoder Options")
    dec.add_argument("--site-name", type=str, help="Radar site identifier")
    dec.add_argument("--lat", type=float, help="Receiver reference latitude")
    dec.add_argument("--lon", type=float, help="Receiver reference longitude")
    dec.add_argument("--max-range", type=float, dest="max_range_nm", help="Max valid CPR decode range (NM)")
    dec.add_argument("--fix", action="store_true", dest="fix_crc", default=None, help="Enable CRC single-bit error correction")
    dec.add_argument("--no-fix", action="store_false", dest="fix_crc", help="Disable CRC error correction")
    dec.add_argument("--fix-two-bits", action="store_true", help="Enable experimental 2-bit CRC syndrome correction on DF17/18")
    dec.add_argument("--no-crc-check", action="store_true", help="Disable CRC filtering (discouraged)")
    dec.add_argument("--modeac", action="store_true", help="Enable SSR Mode 3/A & 3/C decoding")
    dec.add_argument("--metric", action="store_true", help="Use metric units (m, km/h, km)")
    dec.add_argument("--gnss", action="store_true", help="Prefer GNSS/HAE altitude display")
    dec.add_argument("--onlyaddr", action="store_true", help="Display only ICAO addresses")
    dec.add_argument("--show-only", type=str, help="Filter stdout output to a single hex ICAO")
    dec.add_argument("--debug", type=str, help="Debug flags (d, D, c, C, p, n)")

    # TUI / Console
    ui = parser.add_argument_group("Terminal & Output Options")
    ui.add_argument("--interactive", action="store_true", help="Run live interactive terminal radar/table UI")
    ui.add_argument("--tui-mode", choices=["tactical", "classic"], help="Terminal UI layout style")
    ui.add_argument("--interactive-rows", type=int, help="Max rows in interactive table")
    ui.add_argument("--interactive-ttl", type=float, help="Aircraft timeout in seconds")
    ui.add_argument("--interactive-rtl1090", action="store_true", help="RTL1090 style interactive display")
    ui.add_argument("--raw", action="store_true", help="Print raw AVR hex frames (*...;)")
    ui.add_argument("--mlat", action="store_true", help="Display raw frames in Beast ASCII format")
    ui.add_argument("--quiet", action="store_true", help="Suppress console frame output")
    ui.add_argument("--stats", action="store_true", help="Print decoder statistics on exit")
    ui.add_argument("--stats-every", type=float, help="Print decoder statistics every N seconds")

    # Networking
    net = parser.add_argument_group("Network & JSON Options")
    net.add_argument("--net", action="store_true", help="Enable Mode-S TCP networking servers")
    net.add_argument("--net-only", action="store_true", help="Network-only mode (no RTL-SDR or file input)")
    net.add_argument("--net-bind-address", type=str, help="Bind IP address for TCP/Web servers")
    net.add_argument("--net-ri-port", type=str, help="Raw AVR input port(s), comma-separated")
    net.add_argument("--net-ro-port", type=str, help="Raw AVR output port(s), comma-separated")
    net.add_argument("--net-sbs-port", type=str, help="BaseStation/SBS-1 output port(s), comma-separated")
    net.add_argument("--net-bi-port", type=str, help="Beast binary input port(s), comma-separated")
    net.add_argument("--net-bo-port", type=str, help="Beast binary output port(s), comma-separated")
    net.add_argument("--net-ais-port", type=str, help="AIS NMEA !AIVDM TCP port(s), comma-separated")
    net.add_argument("--net-heartbeat", type=float, help="TCP heartbeat interval in seconds (0=off)")
    net.add_argument("--net-verbatim", action="store_true", help="Forward uncorrected messages verbatim")
    net.add_argument("--forward-mlat", action="store_true", help="Forward received MLAT messages")
    net.add_argument("--write-json", type=str, help="Directory to periodically write aircraft/receiver JSON files")
    net.add_argument("--write-json-every", type=float, help="JSON write interval in seconds")
    net.add_argument("--json-location-accuracy", type=int, choices=[0, 1, 2], help="Site location precision in receiver.json")

    # Web UI
    web = parser.add_argument_group("Military Radar Web UI Options")
    web.add_argument("--web", action="store_true", default=None, help="Enable Military Radar Web GUI + WebSocket server")
    web.add_argument("--no-web", action="store_false", dest="web", help="Disable Web GUI")
    web.add_argument("--web-host", type=str, help="Web server bind host")
    web.add_argument("--web-port", type=int, help="Web server port")
    web.add_argument("--html-dir", type=str, help="Custom static web directory override")

    # Tactical & Enrichment
    tac = parser.add_argument_group("Tactical & Flight Enrichment Options")
    tac.add_argument("--cpa-horiz-nm", type=float, help="Horizontal conflict alert threshold (NM)")
    tac.add_argument("--cpa-vert-ft", type=float, help="Vertical conflict alert threshold (ft)")
    tac.add_argument("--aircraft-db", type=str, help="Path to prefix-tree aircraft JSON database directory")
    tac.add_argument("--online-lookup", action="store_true", help="Enable automatic online route/photo enrichment")

    return parser


def parse_config(argv: list[str] | None = None) -> Config:
    parser = build_arg_parser()
    ns = parser.parse_args(argv)
    cfg = Config()

    if ns.config:
        path = Path(ns.config)
        with path.open("rb") as f:
            _apply_toml(cfg, tomllib.load(f))

    # Overlay CLI options explicitly passed
    scalar_fields = [
        "mode", "device_index", "ais_device_index", "gain", "ais_gain", "freq", "ais_freq",
        "sample_rate", "ais_sample_rate", "ppm", "ais_ppm", "hop_sec", "sdr_backend",
        "ifile", "ais_ifile", "iformat", "site_name", "lat", "lon", "max_range_nm",
        "fix_crc", "show_only", "debug", "tui_mode", "interactive_rows",
        "interactive_ttl", "stats_every", "net_bind_address", "net_heartbeat",
        "write_json", "write_json_every", "json_location_accuracy", "web",
        "web_host", "web_port", "html_dir", "cpa_horiz_nm", "cpa_vert_ft", "aircraft_db",
    ]
    for field_name in scalar_fields:
        val = getattr(ns, field_name, None)
        if val is not None:
            setattr(cfg, field_name, val)
            if field_name == "web_port":
                cfg.web_port_explicit = True

    bool_true_fields = [
        "device_status", "enable_agc", "dcfilter", "throttle",
        "fix_two_bits", "no_crc_check", "modeac", "metric", "gnss", "onlyaddr",
        "interactive", "interactive_rtl1090", "raw", "mlat", "quiet", "stats",
        "net", "net_only", "net_verbatim", "forward_mlat", "online_lookup",
    ]
    for field_name in bool_true_fields:
        if getattr(ns, field_name, False):
            setattr(cfg, field_name, True)

    for arg_name, attr_name in [
        ("net_ri_port", "net_ri_ports"),
        ("net_ro_port", "net_ro_ports"),
        ("net_sbs_port", "net_sbs_ports"),
        ("net_bi_port", "net_bi_ports"),
        ("net_bo_port", "net_bo_ports"),
        ("net_ais_port", "net_ais_ports"),
    ]:
        val = getattr(ns, arg_name, None)
        if val is not None:
            setattr(cfg, attr_name, _parse_ports(val))

    mode_aliases = {
        "flight": "air",
        "flights": "air",
        "ship": "sea",
        "ships": "sea",
        "ais": "sea",
        "all": "both",
    }
    cfg.mode = mode_aliases.get(cfg.mode, cfg.mode)

    if cfg.interactive:
        cfg.throttle = True
    if cfg.net_only:
        cfg.net = True
    if cfg.show_only:
        cfg.show_only = cfg.show_only.strip().upper().lstrip("~")

    return cfg
