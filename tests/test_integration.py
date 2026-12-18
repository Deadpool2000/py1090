import asyncio
import json
from pathlib import Path
import tempfile
import unittest
import urllib.request

import websockets

from frame_builder import (
    encode_df17_airborne_pos,
    encode_df17_ident,
    encode_df17_status,
    encode_df17_velocity,
)
from py1090.config import Config
from py1090.core.tracker import AircraftTracker
from py1090.net.json_writer import JsonStateWriter
from py1090.net.web_server import RadarWebServer
from py1090.protocol.modes import decode_mode_s


class TestWebAndJsonIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_web_server_rest_static_and_websocket(self) -> None:
        cfg = Config(
            site_name="TEST COMMAND",
            lat=None,
            lon=None,
            web=True,
            web_host="127.0.0.1",
            web_port=0,
        )
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cfg.web_port = s.getsockname()[1]

        tracker = AircraftTracker(site_lat=cfg.lat, site_lon=cfg.lon)
        frames = [
            encode_df17_ident("A7701A", "MED1", "A2"),
            encode_df17_airborne_pos("A7701A", 28.5562, 77.1000, 15000, False),
            encode_df17_airborne_pos("A7701A", 28.5562, 77.1000, 15000, True),
            encode_df17_velocity("A7701A", 320.0, 90.0, 0),
            encode_df17_status("A7701A", "7700", 1),
            encode_df17_ident("A7701B", "AIC402", "A3"),
            encode_df17_airborne_pos("A7701B", 28.5562, 77.1500, 15300, False),
            encode_df17_airborne_pos("A7701B", 28.5562, 77.1500, 15300, True),
            encode_df17_velocity("A7701B", 330.0, 270.0, 0),
        ]
        for raw in frames:
            msg = decode_mode_s(raw, rssi_dbfs=-14.0, known_icaos=tracker.known_icaos)
            if msg:
                tracker.update(msg)

        def _set_mode(m: str) -> str:
            cfg.mode = m
            return m

        server = RadarWebServer(
            cfg,
            tracker,
            source_desc="RTL-SDR #0",
            on_set_mode=_set_mode,
            get_source_desc=lambda: f"{cfg.mode.upper()}: RTL-SDR #0",
        )
        host, port = await server.start()
        try:
            base = f"http://{host}:{port}"

            def _http_get(url: str, method: str = "GET") -> tuple[int, bytes]:
                req = urllib.request.Request(url, method=method)
                with urllib.request.urlopen(req, timeout=3) as resp:
                    return (resp.status, resp.read())

            st_h, body_h = await asyncio.to_thread(_http_get, f"{base}/api/health")
            self.assertEqual(st_h, 200)
            self.assertEqual(json.loads(body_h)["status"], "ok")

            _, body_mode = await asyncio.to_thread(_http_get, f"{base}/api/mode?mode=both")
            self.assertEqual(json.loads(body_mode)["mode"], "both")

            _, body_ac = await asyncio.to_thread(_http_get, f"{base}/data/aircraft.json")
            ac_data = json.loads(body_ac)
            self.assertEqual(len(ac_data["aircraft"]), 2)

            _, body_html = await asyncio.to_thread(_http_get, f"{base}/")
            html = body_html.decode("utf-8")
            self.assertIn("PY1090", html)
            self.assertIn("rx-mode-switch", html)
            self.assertIn("dos-unit-select", html)

            async with websockets.connect(f"ws://{host}:{port}/ws") as ws:
                raw_msg = await asyncio.wait_for(ws.recv(), timeout=3.0)
                snap = json.loads(raw_msg)
                self.assertEqual(snap["type"], "radar_snapshot")
                self.assertEqual(snap["mode"], "both")
                self.assertFalse(snap["site"]["configured"])
                self.assertIsNotNone(snap["site"]["center_lat"])
                self.assertEqual(len(snap["aircraft"]), 2)
                self.assertGreaterEqual(len(snap["conflicts"]), 1)

                # Switch mode dynamically via WebSocket
                await ws.send(json.dumps({"action": "set_mode", "mode": "sea"}))
                raw_msg2 = await asyncio.wait_for(ws.recv(), timeout=3.0)
                snap2 = json.loads(raw_msg2)
                self.assertEqual(snap2["mode"], "sea")
        finally:
            await server.stop()

    def test_atomic_json_writer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Config(lat=37.6213, lon=-122.3790, write_json=tmpdir)
            tracker = AircraftTracker(site_lat=cfg.lat, site_lon=cfg.lon)
            writer = JsonStateWriter(cfg, tracker)
            writer.write_once(1700000000.0)
            p_ac = Path(tmpdir) / "aircraft.json"
            p_rx = Path(tmpdir) / "receiver.json"
            self.assertTrue(p_ac.is_file())
            self.assertTrue(p_rx.is_file())
            self.assertEqual(json.loads(p_ac.read_text())["now"], 1700000000.0)

    async def test_modern_websockets_process_request_adapter(self) -> None:
        from dataclasses import dataclass
        from unittest.mock import patch
        from websockets.datastructures import Headers

        @dataclass
        class FakeRequest:
            path: str
            headers: Headers

        @dataclass
        class FakeResponse:
            status_code: int
            reason_phrase: str
            headers: Headers
            body: bytes

        server = RadarWebServer(Config(), AircraftTracker())
        req_ws = FakeRequest(path="/ws", headers=Headers([("Upgrade", "websocket")]))
        req_health = FakeRequest(path="/api/health?x=1", headers=Headers())

        with patch("py1090.net.web_server._WsResponse", FakeResponse):
            ws_res = await server._process_http_request(object(), req_ws)
            self.assertIsNone(ws_res)
            http_res = await server._process_http_request(object(), req_health)
            self.assertIsInstance(http_res, FakeResponse)
            self.assertEqual(http_res.status_code, 200)
            self.assertEqual(json.loads(http_res.body.decode("utf-8"))["status"], "ok")
            self.assertIn("Content-Length", http_res.headers)


if __name__ == "__main__":
    unittest.main()
