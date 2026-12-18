import asyncio
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
import urllib.request

from py1090.config import Config, parse_config
from py1090.core.engine import Py1090Engine
from py1090.core.tracker import AircraftTracker
from py1090.net.web_server import RadarWebServer
from py1090.sdr.diagnostics import (
    detect_dvb_kernel_conflicts,
    format_device_report,
    probe_rtlsdr_environment,
)
from py1090.sdr.rtlsdr_ctypes import RTLSDRCommandError, RTLSDRDeviceInfo, RTLSDRNotFoundError
from py1090.tui.terminal import TacticalTerminalUI


class TestDeviceDiagnosticsAndStatus(unittest.TestCase):
    def test_detect_dvb_kernel_conflicts_from_proc_modules(self) -> None:
        with tempfile.NamedTemporaryFile("w", delete=False) as tf:
            tf.write("dvb_usb_rtl28xxu 45056 0 - Live 0xffffffffc0000000\n")
            tf.write("rtl2832_sdr 45056 0 - Live 0xffffffffc0010000\n")
            tf.write("usbcore 300000 1 - Live 0xffffffffc0020000\n")
            path = tf.name
        try:
            mods = detect_dvb_kernel_conflicts(path)
            self.assertEqual(mods, ["dvb_usb_rtl28xxu", "rtl2832_sdr"])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_probe_no_device_with_dvb_conflict_message(self) -> None:
        with (
            patch("py1090.sdr.diagnostics.load_librtlsdr", return_value=object()),
            patch("py1090.sdr.diagnostics.list_rtlsdr_devices", return_value=[]),
            patch("py1090.sdr.diagnostics.detect_dvb_kernel_conflicts", return_value=["dvb_usb_rtl28xxu"]),
        ):
            rep = probe_rtlsdr_environment(test_open=False)
        self.assertFalse(rep["ready"])
        self.assertEqual(rep["status"], "NO_DEVICE")
        self.assertGreaterEqual(len(rep["remediation"]), 3)
        txt = format_device_report(rep)
        self.assertIn("Status          : NO_DEVICE", txt)
        self.assertIn("dvb_usb_rtl28xxu", txt)

    def test_probe_lib_missing(self) -> None:
        with patch("py1090.sdr.diagnostics.load_librtlsdr", side_effect=RTLSDRNotFoundError("no lib")):
            rep = probe_rtlsdr_environment()
        self.assertFalse(rep["ready"])
        self.assertEqual(rep["status"], "LIB_MISSING")

    def test_probe_permission_denied_error_minus_3(self) -> None:
        fake_info = RTLSDRDeviceInfo(index=0, name="Generic RTL2832U OEM")
        with (
            patch("py1090.sdr.diagnostics.load_librtlsdr", return_value=object()),
            patch("py1090.sdr.diagnostics.list_rtlsdr_devices", return_value=[fake_info]),
            patch("py1090.sdr.diagnostics.detect_dvb_kernel_conflicts", return_value=[]),
            patch(
                "py1090.sdr.diagnostics.RTLSDRDevice",
                side_effect=RTLSDRCommandError("rtlsdr_open(0) failed with code -3"),
            ),
        ):
            rep = probe_rtlsdr_environment(test_open=True)
        self.assertFalse(rep["ready"])
        self.assertEqual(rep["status"], "PERMISSION_DENIED")
        self.assertIn("20-rtlsdr.rules", " ".join(rep["remediation"]))

    def test_probe_ready_device(self) -> None:
        fake_info = RTLSDRDeviceInfo(index=0, name="Generic RTL2832U OEM", manufacturer="Realtek", product="RTL2838UHIDIR", serial="00000001")

        class FakeDev:
            def get_supported_gains_tenths(self) -> list[int]:
                return [0, 9, 496]

            def read_sync(self, n: int) -> bytes:
                return b"\x7f" * 1024

            def close(self) -> None:
                pass

        with (
            patch("py1090.sdr.diagnostics.load_librtlsdr", return_value=object()),
            patch("py1090.sdr.diagnostics.list_rtlsdr_devices", return_value=[fake_info]),
            patch("py1090.sdr.diagnostics.detect_dvb_kernel_conflicts", return_value=[]),
            patch("py1090.sdr.diagnostics.RTLSDRDevice", return_value=FakeDev()),
        ):
            rep = probe_rtlsdr_environment(test_open=True)
        self.assertTrue(rep["ready"])
        self.assertEqual(rep["status"], "READY")
        self.assertEqual(rep["devices"][0]["supported_gains_db"], [0.0, 0.9, 49.6])

    def test_cli_flag_and_engine_device_status(self) -> None:
        cfg = parse_config(["--device-status", "--device-index", "1"])
        self.assertTrue(cfg.device_status)
        self.assertEqual(cfg.device_index, 1)

        engine = Py1090Engine(Config(net_only=True))
        engine._record_iq_bytes(524_288, band="AIR 1090MHz", freq_hz=1_090_000_000, sample_rate_hz=2_000_000, gain_db=49.6)
        st = engine.get_device_status()
        self.assertEqual(st["state"], "ONLINE")
        self.assertEqual(st["freq_mhz"], 1090.0)
        self.assertEqual(st["gain_db"], 49.6)
        self.assertEqual(st["iq_bytes"], 524_288)
        self.assertIsNotNone(st["last_iq_age_sec"])

        tui = TacticalTerminalUI(
            engine.cfg,
            engine.tracker,
            source_desc="RTL-SDR #0",
            get_device_status=engine.get_device_status,
        )
        badge, detail = tui._device_status_markup()
        self.assertIn("SDR:ONLINE", badge)
        self.assertIn("1090.000MHz", detail)
        self.assertIsNotNone(tui.render())


class TestWebDeviceEndpoint(unittest.IsolatedAsyncioTestCase):
    async def test_api_device_and_snapshot_device_field(self) -> None:
        cfg = Config(web=True, web_host="127.0.0.1", web_port=0)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            cfg.web_port = s.getsockname()[1]

        tracker = AircraftTracker()
        dev_status = {
            "state": "ONLINE",
            "device_name": "Generic RTL2832U",
            "freq_mhz": 1090.0,
            "sample_rate_mhz": 2.0,
            "gain_db": 49.6,
            "iq_mbps": 4.0,
            "kernel_conflicts": [],
            "error": None,
        }
        server = RadarWebServer(
            cfg,
            tracker,
            source_desc="AIR (1090MHz): RTL-SDR #0",
            get_device_status=lambda: dev_status,
        )
        host, port = await server.start()
        try:
            def _get(url: str) -> dict:
                with urllib.request.urlopen(url, timeout=3) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            d_resp = await asyncio.to_thread(_get, f"http://{host}:{port}/api/device")
            self.assertEqual(d_resp["state"], "ONLINE")
            self.assertEqual(d_resp["iq_mbps"], 4.0)

            s_resp = await asyncio.to_thread(_get, f"http://{host}:{port}/api/snapshot")
            self.assertEqual(s_resp["device"]["device_name"], "Generic RTL2832U")
        finally:
            await server.stop()


if __name__ == "__main__":
    unittest.main()
