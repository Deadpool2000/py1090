"""Built-in single-port HTTP + WebSocket server for the Military Radar Web UI and REST API."""

from __future__ import annotations

import asyncio
from http import HTTPStatus
import json
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import websockets
from websockets.datastructures import Headers

from .. import __version__
from ..config import Config
from ..core.tracker import AircraftTracker
from ..protocol.enrichment import OnlineFlightEnricher

_MIME_OVERRIDES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


class RadarWebServer:
    """Serves the Military Radar Web UI, JSON endpoints, REST API, and /ws live stream."""

    def __init__(self, cfg: Config, tracker: AircraftTracker, source_desc: str = "") -> None:
        self.cfg = cfg
        self.tracker = tracker
        self.source_desc = source_desc
        self.web_root = Path(cfg.html_dir) if cfg.html_dir else (Path(__file__).resolve().parent.parent / "web")
        self.enricher = OnlineFlightEnricher(enabled=cfg.online_lookup)
        self._ws_clients: set[Any] = set()
        self._server: Any = None
        self._broadcast_task: asyncio.Task[None] | None = None

    async def start(self) -> tuple[str, int]:
        host = self.cfg.resolved_web_host()
        base_port = self.cfg.web_port
        candidates = [base_port] if self.cfg.web_port_explicit else list(range(base_port, base_port + 20))
        last_err: OSError | None = None
        for port in candidates:
            try:
                self._server = await websockets.serve(
                    self._ws_handler,
                    host,
                    port,
                    process_request=self._process_http_request,
                    ping_interval=20,
                    ping_timeout=20,
                )
                self.cfg.web_port = port
                self._broadcast_task = asyncio.create_task(self._broadcast_loop())
                return (host, port)
            except OSError as exc:
                last_err = exc
                if self.cfg.web_port_explicit:
                    raise
        assert last_err is not None
        raise last_err

    async def stop(self) -> None:
        if self._broadcast_task:
            self._broadcast_task.cancel()
            try:
                await self._broadcast_task
            except asyncio.CancelledError:
                pass
        for ws in list(self._ws_clients):
            try:
                await ws.close()
            except Exception:
                pass
        self._ws_clients.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _ws_handler(self, websocket: Any, path: str = "/ws") -> None:
        self._ws_clients.add(websocket)
        try:
            # Push initial snapshot immediately upon connect
            snap = self.tracker.tactical_snapshot(site_name=self.cfg.site_name)
            snap["source"] = self.source_desc
            snap["version"] = __version__
            snap["online_lookup"] = self.cfg.online_lookup
            await websocket.send(json.dumps(snap, separators=(",", ":")))
            async for _ in websocket:
                # Future interactive client commands can be handled here
                pass
        except websockets.ConnectionClosed:
            pass
        finally:
            self._ws_clients.discard(websocket)

    async def _broadcast_loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            if not self._ws_clients:
                continue
            snap = self.tracker.tactical_snapshot(site_name=self.cfg.site_name)
            snap["source"] = self.source_desc
            snap["version"] = __version__
            snap["online_lookup"] = self.cfg.online_lookup
            payload = json.dumps(snap, separators=(",", ":"))
            dead: list[Any] = []
            for ws in list(self._ws_clients):
                try:
                    await ws.send(payload)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self._ws_clients.discard(ws)

    async def _process_http_request(
        self,
        path: str,
        request_headers: Headers,
    ) -> tuple[HTTPStatus, list[tuple[str, str]], bytes] | None:
        clean_path = path.split("?", 1)[0]
        upgrade = request_headers.get("Upgrade", "").lower()
        if clean_path == "/ws" and upgrade == "websocket":
            return None

        if clean_path == "/data/aircraft.json":
            return self._json_response(self.tracker.aircraft_json_payload())
        if clean_path == "/data/receiver.json":
            rec: dict[str, Any] = {
                "version": f"py1090-{__version__}",
                "refresh": 1000,
                "history": 0,
            }
            if self.tracker.site_lat is not None and self.tracker.site_lon is not None:
                rec["lat"] = round(self.tracker.site_lat, 5)
                rec["lon"] = round(self.tracker.site_lon, 5)
            return self._json_response(rec)
        if clean_path == "/data/stats.json":
            return self._json_response(self.tracker.stats.to_dict())
        if clean_path == "/api/snapshot":
            snap = self.tracker.tactical_snapshot(site_name=self.cfg.site_name)
            snap["source"] = self.source_desc
            snap["version"] = __version__
            snap["online_lookup"] = self.cfg.online_lookup
            return self._json_response(snap)
        if clean_path.startswith("/api/enrich/"):
            icao = clean_path.split("/api/enrich/", 1)[1].strip("/").upper()
            qs = parse_qs(path.split("?", 1)[1]) if "?" in path else {}
            cs = (qs.get("callsign") or [""])[0]
            if not cs and icao in self.tracker.aircraft:
                cs = self.tracker.aircraft[icao].callsign or ""
            details = await asyncio.to_thread(self.enricher.fetch_details, icao, cs)
            return self._json_response(details)
        if clean_path == "/api/health":
            return self._json_response({"status": "ok", "version": __version__})

        # Static file serving
        rel = "index.html" if clean_path in ("/", "") else clean_path.lstrip("/")
        candidate = (self.web_root / rel).resolve()
        root_resolved = self.web_root.resolve()
        if root_resolved not in candidate.parents and candidate != root_resolved:
            return (HTTPStatus.FORBIDDEN, [("Content-Type", "text/plain")], b"Forbidden")
        if not candidate.is_file():
            return (HTTPStatus.NOT_FOUND, [("Content-Type", "text/plain")], b"Not Found")

        ext = candidate.suffix.lower()
        ctype = _MIME_OVERRIDES.get(ext) or mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        headers = [
            ("Content-Type", ctype),
            ("Cache-Control", "no-cache"),
        ]
        return (HTTPStatus.OK, headers, candidate.read_bytes())

    @staticmethod
    def _json_response(data: dict[str, Any]) -> tuple[HTTPStatus, list[tuple[str, str]], bytes]:
        body = json.dumps(data, separators=(",", ":")).encode("utf-8")
        return (
            HTTPStatus.OK,
            [
                ("Content-Type", "application/json; charset=utf-8"),
                ("Cache-Control", "no-store"),
                ("Access-Control-Allow-Origin", "*"),
            ],
            body,
        )
