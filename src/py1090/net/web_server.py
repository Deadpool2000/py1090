"""Built-in single-port HTTP + WebSocket server for the Military Radar Web UI and REST API."""

from __future__ import annotations

import asyncio
from http import HTTPStatus
import json
import mimetypes
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs

import websockets
from websockets.datastructures import Headers

try:
    from websockets.http11 import Response as _WsResponse
except ImportError:  # websockets < 13.0 legacy server
    _WsResponse = None  # type: ignore[misc,assignment]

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

    def __init__(
        self,
        cfg: Config,
        tracker: AircraftTracker,
        source_desc: str = "",
        on_set_mode: Callable[[str], str] | None = None,
        get_source_desc: Callable[[], str] | None = None,
        get_device_status: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.cfg = cfg
        self.tracker = tracker
        self.source_desc = source_desc
        self.on_set_mode = on_set_mode
        self.get_source_desc = get_source_desc
        self.get_device_status = get_device_status
        self.web_root = Path(cfg.html_dir) if cfg.html_dir else (Path(__file__).resolve().parent.parent / "web")
        self.enricher = OnlineFlightEnricher(enabled=cfg.online_lookup)
        self._ws_clients: set[Any] = set()
        self._server: Any = None
        self._broadcast_task: asyncio.Task[None] | None = None

    def _build_snapshot_dict(self) -> dict[str, Any]:
        snap = self.tracker.tactical_snapshot(site_name=self.cfg.site_name, mode=self.cfg.mode)
        snap["source"] = self.get_source_desc() if self.get_source_desc else self.source_desc
        snap["version"] = __version__
        snap["online_lookup"] = self.cfg.online_lookup
        if self.get_device_status is not None:
            snap["device"] = self.get_device_status()
        return snap

    def _build_snapshot_json(self) -> str:
        return json.dumps(self._build_snapshot_dict(), separators=(",", ":"))

    async def _push_now(self) -> None:
        if not self._ws_clients:
            return
        payload = self._build_snapshot_json()
        dead: list[Any] = []
        for ws in list(self._ws_clients):
            try:
                await ws.send(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._ws_clients.discard(ws)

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
            await websocket.send(self._build_snapshot_json())
            async for raw_msg in websocket:
                try:
                    cmd = json.loads(raw_msg)
                except Exception:
                    continue
                if isinstance(cmd, dict) and cmd.get("action") == "set_mode" and self.on_set_mode:
                    mode_val = str(cmd.get("mode", "")).strip()
                    try:
                        self.on_set_mode(mode_val)
                        await self._push_now()
                    except ValueError:
                        pass
        except websockets.ConnectionClosed:
            pass
        finally:
            self._ws_clients.discard(websocket)

    async def _broadcast_loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            await self._push_now()

    async def _process_http_request(self, arg1: Any, arg2: Any) -> Any:
        """Handle HTTP requests across both websockets <13 (path, headers) and >=13 (conn, request)."""
        if isinstance(arg1, str):
            path = arg1
            request_headers = arg2
            modern = False
        else:
            path = getattr(arg2, "path", "/")
            request_headers = getattr(arg2, "headers", Headers())
            modern = True

        result = await self._route_http_request(path, request_headers)
        if result is None:
            return None
        if modern and _WsResponse is not None:
            status, hdrs, body = result
            resp_headers = Headers(hdrs)
            if "Content-Length" not in resp_headers:
                resp_headers["Content-Length"] = str(len(body))
            return _WsResponse(int(status), status.phrase, resp_headers, body)
        return result

    async def _route_http_request(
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
            return self._json_response(self._build_snapshot_dict())
        if clean_path == "/api/device":
            if self.get_device_status is not None:
                return self._json_response(self.get_device_status())
            from ..sdr.diagnostics import probe_rtlsdr_environment
            return self._json_response(
                probe_rtlsdr_environment(device_index=self.cfg.device_index, test_open=False)
            )
        if clean_path == "/api/mode":
            qs = parse_qs(path.split("?", 1)[1]) if "?" in path else {}
            req_mode = (qs.get("mode") or [""])[0]
            if req_mode and self.on_set_mode is not None:
                try:
                    applied = self.on_set_mode(req_mode)
                except ValueError as exc:
                    return (
                        HTTPStatus.BAD_REQUEST,
                        [("Content-Type", "application/json")],
                        json.dumps({"error": str(exc)}).encode("utf-8"),
                    )
            else:
                applied = self.cfg.mode
            return self._json_response({
                "mode": applied,
                "source": self.get_source_desc() if self.get_source_desc else self.source_desc,
            })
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
