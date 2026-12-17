"""Rich-powered Tactical Terminal Radar UI and classic tabular interactive view."""

from __future__ import annotations

from datetime import datetime, timezone
import math
import select
import sys
try:
    import termios
    import tty
except ImportError:  # pragma: no cover
    termios = None  # type: ignore
    tty = None  # type: ignore
import time
from typing import Any, Callable

from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from ..config import Config
from ..core.models import AircraftState, ConflictAlert, VesselState
from ..core.tracker import AircraftTracker


class TacticalTerminalUI:
    """Live terminal dashboard supporting Tactical Radar PPI + Classic tabular view."""

    def __init__(
        self,
        cfg: Config,
        tracker: AircraftTracker,
        source_desc: str,
        web_url: str | None = None,
        on_set_mode: Callable[[str], str] | None = None,
        get_source_desc: Callable[[], str] | None = None,
        get_device_status: Callable[[], dict[str, Any]] | None = None,
        on_quit: Callable[[], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.tracker = tracker
        self.source_desc = source_desc
        self.web_url = web_url
        self.on_set_mode = on_set_mode
        self.get_source_desc = get_source_desc
        self.get_device_status = get_device_status
        self.on_quit = on_quit
        self.console = Console()
        self._sweep_deg = 0.0
        self._live: Live | None = None
        self._orig_termios: list | None = None

    def _render_ppi_scope(
        self,
        aircraft: list[AircraftState],
        vessels: list[VesselState],
        conflicts: list[ConflictAlert],
        width: int = 44,
        height: int = 21,
    ) -> Panel:
        """Render a crisp ASCII/Unicode PPI tactical radar scope."""
        grid = [[" " for _ in range(width)] for _ in range(height)]
        styles: list[list[str]] = [["dim green" for _ in range(width)] for _ in range(height)]

        cx = width // 2
        cy = height // 2
        rx = max(6.0, (width - 4) * 0.48)
        ry = max(4.0, (height - 2) * 0.48)
        max_rng = min(self.cfg.max_range_nm, 180.0)

        # Draw outer & inner concentric range rings
        for ring_frac, ch in ((1.0, "·"), (0.66, "·"), (0.33, "·")):
            steps = 160
            for k in range(steps):
                ang = (2.0 * math.pi * k) / steps
                gx = int(round(cx + rx * ring_frac * math.cos(ang)))
                gy = int(round(cy + ry * ring_frac * math.sin(ang)))
                if 0 <= gx < width and 0 <= gy < height:
                    grid[gy][gx] = ch
                    styles[gy][gx] = "green4"

        # Crosshairs
        for x in range(1, width - 1):
            if grid[cy][x] == " ":
                grid[cy][x] = "─"
                styles[cy][x] = "green4"
        for y in range(1, height - 1):
            if grid[y][cx] == " ":
                grid[y][cx] = "│"
                styles[y][cx] = "green4"

        # Rotating sweep vector
        self._sweep_deg = (self._sweep_deg + 15.0) % 360.0
        s_rad = math.radians(self._sweep_deg)
        for step in range(2, 14):
            frac = step / 14.0
            sx = int(round(cx + rx * frac * math.sin(s_rad)))
            sy = int(round(cy - ry * frac * math.cos(s_rad)))
            if 0 <= sx < width and 0 <= sy < height and grid[sy][sx] in (" ", "·", "─", "│"):
                grid[sy][sx] = "░"
                styles[sy][sx] = "bright_green"

        # Site origin & cardinal labels
        grid[cy][cx] = "┼"
        styles[cy][cx] = "bold bright_cyan"
        grid[0][cx] = "N"
        styles[0][cx] = "bold green"
        grid[height - 1][cx] = "S"
        styles[height - 1][cx] = "bold green"
        grid[cy][0] = "W"
        styles[cy][0] = "bold green"
        grid[cy][width - 1] = "E"
        styles[cy][width - 1] = "bold green"

        conflict_icaos = {c.icao_a for c in conflicts} | {c.icao_b for c in conflicts}
        ref_center = self.tracker.reference_center()
        if ref_center is None:
            # No CPR positions decoded yet; render clean empty scope centered at origin
            txt = Text()
            for y in range(height):
                for x in range(width):
                    txt.append(grid[y][x], style=styles[y][x])
                if y < height - 1:
                    txt.append("\n")
            return Panel(
                txt,
                title="[bold green]PPI SCOPE (AWAITING CPR FIX)[/]",
                border_style="green",
                padding=(0, 1),
            )

        ref_lat, ref_lon = ref_center
        cos_lat = max(0.2, math.cos(math.radians(ref_lat)))

        for ac in aircraft:
            if ac.lat is None or ac.lon is None:
                continue
            dx_nm = (ac.lon - ref_lon) * 60.0 * cos_lat
            dy_nm = (ac.lat - ref_lat) * 60.0
            norm_x = dx_nm / max_rng
            norm_y = -dy_nm / max_rng
            if math.hypot(norm_x, norm_y) > 1.05:
                continue
            px = int(round(cx + norm_x * rx))
            py = int(round(cy + norm_y * ry))
            if not (1 <= px < width - 1 and 1 <= py < height - 1):
                continue

            if ac.is_emergency:
                sym, sty = "✦", "bold blink bright_red"
            elif ac.icao in conflict_icaos:
                sym, sty = "◆", "bold bright_yellow"
            elif ac.is_military:
                sym, sty = "▲", "bold bright_cyan"
            else:
                sym, sty = "•", "bold bright_green"

            grid[py][px] = sym
            styles[py][px] = sty

            tag = (ac.callsign or ac.icao)[:6]
            for idx, ch in enumerate(tag):
                tx = px + 1 + idx
                if 1 <= tx < width - 1 and grid[py][tx] in (" ", "·", "─", "░"):
                    grid[py][tx] = ch
                    styles[py][tx] = sty

        for v in vessels:
            if v.lat is None or v.lon is None:
                continue
            dx_nm = (v.lon - ref_lon) * 60.0 * cos_lat
            dy_nm = (v.lat - ref_lat) * 60.0
            norm_x = dx_nm / max_rng
            norm_y = -dy_nm / max_rng
            if math.hypot(norm_x, norm_y) > 1.05:
                continue
            px = int(round(cx + norm_x * rx))
            py = int(round(cy + norm_y * ry))
            if not (1 <= px < width - 1 and 1 <= py < height - 1):
                continue

            if v.is_emergency:
                sym, sty = "✦", "bold blink bright_red"
            elif v.is_military:
                sym, sty = "▽", "bold bright_cyan"
            else:
                sym, sty = "▽", "bold bright_yellow"

            grid[py][px] = sym
            styles[py][px] = sty
            tag = (v.name or v.mmsi)[-6:]
            for idx, ch in enumerate(tag):
                tx = px + 1 + idx
                if 1 <= tx < width - 1 and grid[py][tx] in (" ", "·", "─", "░"):
                    grid[py][tx] = ch
                    styles[py][tx] = sty

        txt = Text()
        for y in range(height):
            for x in range(width):
                txt.append(grid[y][x], style=styles[y][x])
            if y < height - 1:
                txt.append("\n")

        return Panel(
            txt,
            title=f"[bold green]PPI SCOPE ({int(max_rng)} NM)[/]",
            border_style="green",
            padding=(0, 1),
        )

    def _render_table(
        self,
        aircraft: list[AircraftState],
        vessels: list[VesselState],
        conflicts: list[ConflictAlert],
        now: float,
    ) -> Table:
        is_classic = self.cfg.tui_mode == "classic" or self.cfg.interactive_rtl1090
        sea_only = self.cfg.mode == "sea"
        table = Table(
            expand=True,
            show_header=True,
            header_style="bold bright_green on grey11",
            border_style="green" if not is_classic else "bright_black",
            padding=(0, 1),
        )
        table.add_column("ID/MMSI" if sea_only or vessels else "HEX", style="cyan", no_wrap=True, width=9 if vessels else 7)
        table.add_column("CALL/NAME", style="bold white", no_wrap=True, width=10)
        table.add_column("TYPE" if sea_only else "SQK/TP", justify="center", width=6)
        table.add_column("ALT/ST" if not sea_only else "STATUS", justify="right", width=7)
        if not is_classic:
            table.add_column("V/S", justify="right", width=6)
        table.add_column("SPD", justify="right", width=5)
        table.add_column("HDG", justify="right", width=5)
        if is_classic:
            table.add_column("LAT", justify="right", width=8)
            table.add_column("LON", justify="right", width=9)
        else:
            table.add_column("RNG", justify="right", width=6)
            table.add_column("BRG", justify="right", width=5)
        table.add_column("RSSI", justify="right", width=6)
        table.add_column("MSG", justify="right", width=5)
        table.add_column("AGE", justify="right", width=4)

        conflict_icaos = {c.icao_a for c in conflicts} | {c.icao_b for c in conflicts}
        max_rows = max(5, self.cfg.interactive_rows)
        rows_added = 0

        for ac in aircraft:
            if rows_added >= max_rows:
                break
            rows_added += 1
            alt = ac.display_altitude
            if ac.on_ground:
                alt_s = "GND"
            elif alt is not None:
                if self.cfg.metric:
                    alt_s = f"{int(round(alt * 0.3048))}m"
                else:
                    alt_s = f"{alt}"
            else:
                alt_s = "---"

            spd_s = "---"
            if ac.speed_kt is not None:
                val = ac.speed_kt * 1.852 if self.cfg.metric else ac.speed_kt
                spd_s = f"{int(round(val))}"

            hdg_val = ac.track_deg if ac.track_deg is not None else ac.heading_deg
            hdg_s = f"{int(round(hdg_val)):03d}°" if hdg_val is not None else "---"

            vs_s = "---"
            if ac.vertical_rate_fpm is not None:
                if ac.vertical_rate_fpm > 150:
                    vs_s = f"[green]↑{ac.vertical_rate_fpm}[/]"
                elif ac.vertical_rate_fpm < -150:
                    vs_s = f"[yellow]↓{abs(ac.vertical_rate_fpm)}[/]"
                else:
                    vs_s = "  0"

            rssi = ac.avg_rssi_dbfs
            rssi_s = f"{rssi:.1f}" if rssi is not None else "---"
            age_s = f"{int(max(0, now - ac.last_seen))}s"

            row_style = ""
            if ac.is_emergency:
                row_style = "bold bright_red"
            elif ac.icao in conflict_icaos:
                row_style = "bold yellow"
            elif ac.is_military:
                row_style = "bright_cyan"

            sqk_s = ac.squawk or "----"
            if ac.is_emergency:
                sqk_s = f"[bold white on red]{sqk_s}[/]"

            if is_classic:
                lat_s = f"{ac.lat:.4f}" if ac.lat is not None else "---"
                lon_s = f"{ac.lon:.4f}" if ac.lon is not None else "---"
                table.add_row(
                    ac.icao,
                    ac.callsign or "--------",
                    sqk_s,
                    alt_s,
                    spd_s,
                    hdg_s,
                    lat_s,
                    lon_s,
                    rssi_s,
                    str(ac.messages),
                    age_s,
                    style=row_style,
                )
            else:
                if ac.distance_nm is not None:
                    rng_val = ac.distance_nm * 1.852 if self.cfg.metric else ac.distance_nm
                    rng_s = f"{rng_val:.1f}"
                else:
                    rng_s = "---"
                brg_s = f"{int(round(ac.bearing_deg)):03d}°" if ac.bearing_deg is not None else "---"
                table.add_row(
                    ac.icao,
                    ac.callsign or (ac.registration or "--------"),
                    sqk_s,
                    alt_s,
                    vs_s,
                    spd_s,
                    hdg_s,
                    rng_s,
                    brg_s,
                    rssi_s,
                    str(ac.messages),
                    age_s,
                    style=row_style,
                )

        for v in vessels:
            if rows_added >= max_rows:
                break
            rows_added += 1
            spd_s = "---"
            if v.speed_kt is not None:
                val = v.speed_kt * 1.852 if self.cfg.metric else v.speed_kt
                spd_s = f"{val:.1f}"
            hdg_val = v.track_deg if v.track_deg is not None else v.heading_deg
            hdg_s = f"{int(round(hdg_val)):03d}°" if hdg_val is not None else "---"
            rssi = v.avg_rssi_dbfs
            rssi_s = f"{rssi:.1f}" if rssi is not None else "---"
            age_s = f"{int(max(0, now - v.last_seen))}s"
            v_style = "bold bright_red" if v.is_emergency else ("bright_cyan" if v.is_military else "bright_yellow")
            cat_s = (v.ship_category or "SEA")[:6]
            st_s = (v.nav_status or "SEA")[:7]
            if is_classic:
                lat_s = f"{v.lat:.4f}" if v.lat is not None else "---"
                lon_s = f"{v.lon:.4f}" if v.lon is not None else "---"
                table.add_row(
                    v.mmsi,
                    (v.name or v.callsign or v.mmsi)[:10],
                    cat_s,
                    st_s,
                    spd_s,
                    hdg_s,
                    lat_s,
                    lon_s,
                    rssi_s,
                    str(v.messages),
                    age_s,
                    style=v_style,
                )
            else:
                rng_s = (
                    f"{(v.distance_nm * 1.852 if self.cfg.metric else v.distance_nm):.1f}"
                    if v.distance_nm is not None
                    else "---"
                )
                brg_s = f"{int(round(v.bearing_deg)):03d}°" if v.bearing_deg is not None else "---"
                table.add_row(
                    v.mmsi,
                    (v.name or v.callsign or v.mmsi)[:10],
                    cat_s,
                    st_s,
                    "SEA",
                    spd_s,
                    hdg_s,
                    rng_s,
                    brg_s,
                    rssi_s,
                    str(v.messages),
                    age_s,
                    style=v_style,
                )
        return table

    def _mode_tabs_markup(self) -> str:
        m = self.cfg.mode
        def _tab(key: str, val: str, label: str) -> str:
            if m == val:
                return f"[bold black on bright_green] {key}:{label} [/]"
            return f"[dim green]{key}:{label}[/]"
        return f"{_tab('1/A', 'air', 'AIR')} {_tab('2/S', 'sea', 'SEA')} {_tab('3/B', 'both', 'BOTH')}  [dim]T:VIEW  Q:QUIT[/]"

    def handle_key(self, ch: str) -> bool:
        """Process a single interactive keystroke. Returns True if state changed."""
        k = ch.lower()
        if k in ("1", "a"):
            if self.on_set_mode:
                self.on_set_mode("air")
            else:
                self.cfg.mode = "air"
            return True
        if k in ("2", "s"):
            if self.on_set_mode:
                self.on_set_mode("sea")
            else:
                self.cfg.mode = "sea"
            return True
        if k in ("3", "b"):
            if self.on_set_mode:
                self.on_set_mode("both")
            else:
                self.cfg.mode = "both"
            return True
        if k == "t":
            self.cfg.tui_mode = "classic" if self.cfg.tui_mode == "tactical" else "tactical"
            return True
        if k == "q" and self.on_quit:
            self.on_quit()
            return True
        return False

    def poll_keys(self) -> None:
        if self._orig_termios is None:
            return
        try:
            while select.select([sys.stdin], [], [], 0)[0]:
                ch = sys.stdin.read(1)
                if not ch:
                    break
                self.handle_key(ch)
        except Exception:
            pass

    def _device_status_markup(self) -> tuple[str, str]:
        """Return (header_badge_markup, footer_detail_markup) for SDR device status."""
        if not self.get_device_status:
            return ("[dim]SDR:ACTIVE[/]", "")
        dev = self.get_device_status()
        state = str(dev.get("state", "UNKNOWN"))
        mbps = dev.get("iq_mbps", 0.0)
        freq = dev.get("freq_mhz")
        gain = dev.get("gain_db")
        conflicts = dev.get("kernel_conflicts") or []
        err = dev.get("error")

        if state == "ONLINE":
            badge = f"[bold bright_green]SDR:ONLINE {mbps:.1f}MB/s[/]"
        elif state == "RECONNECTING":
            badge = f"[bold black on yellow] SDR:RECONNECT ({dev.get('reconnects', 0)}) [/]"
        elif state == "ERROR":
            badge = "[bold white on red] SDR:ERROR [/]"
        elif state in ("FILE", "NET_ONLY"):
            badge = f"[bold cyan]SDR:{state}[/]"
        else:
            badge = f"[yellow]SDR:{state}[/]"

        parts = []
        if freq is not None:
            parts.append(f"{freq:.3f}MHz")
        if gain is not None:
            parts.append(f"G:{gain}")
        if conflicts:
            parts.append(f"[bold red]DVB CONFLICT:{','.join(conflicts)}[/]")
        if err:
            parts.append(f"[red]ERR:{str(err)[:45]}[/]")
        detail = " · ".join(parts)
        return (badge, detail)

    def render(self) -> Layout | Panel:
        now = time.time()
        self.tracker.prune_stale(now)
        conflicts = self.tracker.compute_conflicts(now)
        all_ac = sorted(
            self.tracker.snapshot_aircraft(),
            key=lambda a: (not a.is_emergency, not a.is_military, -a.messages, a.icao),
        )
        all_vessels = sorted(
            self.tracker.snapshot_vessels(),
            key=lambda v: (not v.is_emergency, not v.is_military, -v.messages, v.mmsi),
        )
        aircraft = [] if self.cfg.mode == "sea" else all_ac
        vessels = [] if self.cfg.mode == "air" else all_vessels
        src_desc = self.get_source_desc() if self.get_source_desc else self.source_desc
        dev_badge, dev_detail = self._device_status_markup()
        stats = self.tracker.stats
        pos_count = sum(1 for a in aircraft if a.lat is not None) + sum(1 for v in vessels if v.lat is not None)
        total_targets = len(aircraft) + len(vessels)
        utc_str = datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")

        if self.cfg.tui_mode == "classic" or self.cfg.interactive_rtl1090:
            header = (
                f"[bold green]PY1090 CLASSIC[/] | {self._mode_tabs_markup()} | {dev_badge} | {utc_str} | "
                f"Air: {len(aircraft)} Sea: {len(vessels)} ({pos_count} pos) | {stats.msg_rate_1s(now):.1f}/s"
            )
            sub = f"[dim]{src_desc}[/]" + (f" | {dev_detail}" if dev_detail else "")
            return Panel(
                self._render_table(aircraft, vessels, conflicts, now),
                title=header,
                subtitle=sub,
                border_style="green",
            )

        layout = Layout()
        layout.split_column(
            Layout(name="header", size=3),
            Layout(name="body", ratio=1),
            Layout(name="footer", size=4),
        )

        emergencies = [a for a in aircraft if a.is_emergency]
        v_emerg = [v for v in vessels if v.is_emergency]
        alert_txt = ""
        if emergencies:
            alert_txt = f"  [bold white on red] ! EMERGENCY: {emergencies[0].display_label} SQK {emergencies[0].squawk or emergencies[0].emergency_state} ! [/]"
        elif v_emerg:
            alert_txt = f"  [bold white on red] ! MARITIME SOS: {v_emerg[0].display_label} ({v_emerg[0].mmsi}) ! [/]"
        elif conflicts:
            c0 = conflicts[0]
            alert_txt = f"  [bold black on yellow] ! CPA CONFLICT: {c0.callsign_a}/{c0.callsign_b} {c0.cpa_nm:.1f}NM {c0.vertical_ft}FT ! [/]"

        hdr = (
            f"[bold bright_green]◈ {self.cfg.site_name}[/]  "
            f"{self._mode_tabs_markup()}  "
            f"{dev_badge}  "
            f"[cyan]{utc_str}[/]  "
            f"AIR:[bold white]{len(aircraft)}[/] SEA:[bold yellow]{len(vessels)}[/] "
            f"([green]{pos_count} POS[/])  "
            f"[bold green]{stats.msg_rate_1s(now):.1f}/s[/]"
            f"{alert_txt}"
        )
        layout["header"].update(Panel(hdr, border_style="green"))

        layout["body"].split_row(
            Layout(self._render_ppi_scope(aircraft, vessels, conflicts), name="scope", ratio=4),
            Layout(
                Panel(
                    self._render_table(aircraft, vessels, conflicts, now),
                    title=f"[bold green]TACTICAL TRACK LIST ({total_targets})[/]",
                    border_style="green",
                    padding=(0, 0),
                ),
                name="table",
                ratio=6,
            ),
        )

        df_summary = " ".join(f"DF{k}:{v}" for k, v in sorted(stats.df_counts.items()))
        web_info = f" | WEB: [bold cyan]{self.web_url}[/]" if self.web_url else ""
        dev_extra = f" | {dev_detail}" if dev_detail else ""
        footer_text = (
            f"[green]ADS-B OK:[/] {stats.valid_crc} ([yellow]1b:{stats.fixed_1bit}[/]/[red]bad:{stats.bad_crc}[/])  "
            f"[yellow]AIS:[/] {stats.ais_messages} (A:{stats.ais_ch_a}/B:{stats.ais_ch_b})  "
            f"[cyan]CPR G/L:[/] {stats.cpr_global_ok}/{stats.cpr_local_ok}  "
            f"[dim]SRC:[/] {src_desc}{dev_extra}"
            f"{web_info}\n"
            f"[dim green]FRAMES:[/] {df_summary or 'awaiting RF frames...'}  [dim]| NOISE: {stats.noise_floor_dbfs:.1f} dBFS[/]"
        )
        layout["footer"].update(Panel(footer_text, title="[green]DECODER TELEMETRY[/]", border_style="green"))
        return layout

    def start(self) -> None:
        if termios is not None and tty is not None and sys.stdin.isatty():
            try:
                fd = sys.stdin.fileno()
                self._orig_termios = termios.tcgetattr(fd)
                tty.setcbreak(fd)
            except Exception:
                self._orig_termios = None
        self._live = Live(
            self.render(),
            console=self.console,
            refresh_per_second=6,
            screen=True,
        )
        self._live.start()

    def refresh(self) -> None:
        self.poll_keys()
        if self._live is not None:
            self._live.update(self.render(), refresh=True)

    def stop(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None
        if self._orig_termios is not None and termios is not None:
            try:
                termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._orig_termios)
            except Exception:
                pass
            self._orig_termios = None
