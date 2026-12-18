"""Hardware, driver, and live streaming diagnostics for RTL-SDR receivers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .rtlsdr_ctypes import (
    RTLSDRDevice,
    RTLSDRNotFoundError,
    list_rtlsdr_devices,
    load_librtlsdr,
)

_DVB_CONFLICT_MODULES = ("dvb_usb_rtl28xxu", "rtl2832_sdr", "rtl2832")


def detect_dvb_kernel_conflicts(proc_modules_path: str = "/proc/modules") -> list[str]:
    """Return loaded Linux DVB kernel modules that can conflict with librtlsdr."""
    path = Path(proc_modules_path)
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []

    loaded = {line.split(None, 1)[0] for line in lines if line.strip()}
    return [mod for mod in _DVB_CONFLICT_MODULES if mod in loaded]


def probe_rtlsdr_environment(
    device_index: int = 0,
    test_open: bool = True,
    proc_modules_path: str = "/proc/modules",
) -> dict[str, Any]:
    """Inspect librtlsdr availability, attached USB dongles, and kernel driver state."""
    conflicts = detect_dvb_kernel_conflicts(proc_modules_path)
    report: dict[str, Any] = {
        "librtlsdr_loaded": False,
        "librtlsdr_error": None,
        "device_count": 0,
        "devices": [],
        "kernel_conflicts": conflicts,
        "ready": False,
        "status": "UNKNOWN",
        "message": "",
        "remediation": [],
    }

    try:
        load_librtlsdr()
        report["librtlsdr_loaded"] = True
    except RTLSDRNotFoundError as exc:
        report["librtlsdr_error"] = str(exc)
        report["status"] = "LIB_MISSING"
        report["message"] = "librtlsdr shared library is not installed or could not be loaded."
        report["remediation"] = [
            "Install RTL-SDR drivers: sudo apt install rtl-sdr librtlsdr2 librtlsdr-dev",
        ]
        return report

    try:
        devs = list_rtlsdr_devices()
    except Exception as exc:
        report["status"] = "OPEN_ERROR"
        report["message"] = f"Failed to enumerate RTL-SDR USB devices: {exc}"
        return report

    report["device_count"] = len(devs)
    for info in devs:
        entry: dict[str, Any] = {
            "index": info.index,
            "name": info.name,
            "manufacturer": info.manufacturer,
            "product": info.product,
            "serial": info.serial,
            "open_ok": None,
            "open_error": None,
            "supported_gains_db": [],
            "read_ok": None,
        }
        if test_open:
            dev: RTLSDRDevice | None = None
            try:
                dev = RTLSDRDevice(device_index=info.index, gain_db=49.6)
                entry["open_ok"] = True
                gains = dev.get_supported_gains_tenths()
                entry["supported_gains_db"] = [round(g / 10.0, 1) for g in gains]
                chunk = dev.read_sync(16_384)
                entry["read_ok"] = len(chunk) > 0
            except Exception as exc:
                entry["open_ok"] = False
                entry["read_ok"] = False
                entry["open_error"] = str(exc)
            finally:
                if dev is not None:
                    dev.close()
        report["devices"].append(entry)

    if len(devs) == 0:
        report["status"] = "NO_DEVICE"
        report["message"] = "No RTL-SDR USB dongle detected by librtlsdr."
        remediation = [
            "Plug the RTL-SDR dongle firmly into a direct USB port (avoid unpowered hubs/loose extensions).",
            "Verify Linux USB detection with: lsusb (look for Realtek 0bda:2838 or 0bda:2832).",
            "Check recent USB disconnects/timeouts with: dmesg -T | tail -n 25",
        ]
        if conflicts:
            remediation.append(
                f"DVB modules ({', '.join(conflicts)}) are loaded; blacklist them if Linux grabs the tuner on plug-in: "
                "echo -e 'blacklist dvb_usb_rtl28xxu\\nblacklist rtl2832\\nblacklist rtl2832_sdr' | sudo tee /etc/modprobe.d/blacklist-rtlsdr.conf"
            )
        report["remediation"] = remediation
        return report

    target = next((d for d in report["devices"] if d["index"] == device_index), report["devices"][0])
    if test_open and not (target.get("open_ok") and target.get("read_ok")):
        err = target.get("open_error") or "IQ read returned 0 bytes"
        if "code -3" in err or "permission" in err.lower():
            report["status"] = "PERMISSION_DENIED"
            report["message"] = (
                f"RTL-SDR #{target['index']} ({target['name']}) USB access denied ({err})."
            )
            report["remediation"] = [
                "Install udev rules for RTL-SDR (0bda:2832 & 0bda:2838): "
                "printf 'SUBSYSTEM==\"usb\", ATTRS{idVendor}==\"0bda\", ATTRS{idProduct}==\"2838\", GROUP=\"plugdev\", MODE=\"0666\"\\n"
                "SUBSYSTEM==\"usb\", ATTRS{idVendor}==\"0bda\", ATTRS{idProduct}==\"2832\", GROUP=\"plugdev\", MODE=\"0666\"\\n' "
                "| sudo tee /etc/udev/rules.d/20-rtlsdr.rules",
                "Reload udev & add your user to plugdev: sudo udevadm control --reload-rules && sudo udevadm trigger && sudo usermod -aG plugdev $USER",
                "Unplug and re-plug the RTL-SDR USB dongle (or log out and back in), then re-run `py1090 --device-status`.",
            ]
        elif conflicts:
            report["status"] = "KERNEL_DRIVER_CONFLICT"
            report["message"] = (
                f"RTL-SDR #{target['index']} ({target['name']}) failed to open/stream ({err}) "
                f"while DVB modules ({', '.join(conflicts)}) are loaded."
            )
            report["remediation"] = [
                f"Unload DVB modules now: sudo modprobe -r {' '.join(conflicts)}",
                "Blacklist permanently: echo -e 'blacklist dvb_usb_rtl28xxu\\nblacklist rtl2832\\nblacklist rtl2832_sdr' | sudo tee /etc/modprobe.d/blacklist-rtlsdr.conf",
                "Unplug and re-plug the RTL-SDR dongle, then re-run `./py1090 --device-status`.",
            ]
        else:
            report["status"] = "OPEN_ERROR"
            report["message"] = f"RTL-SDR #{target['index']} detected but failed test read: {err}"
            report["remediation"] = [
                "Close any other SDR process using the dongle (e.g. rtl_tcp, gqrx, another py1090 instance).",
                "Verify USB permissions / udev rules for rtl-sdr or unplug and replug the dongle.",
            ]
        return report

    report["ready"] = True
    report["status"] = "READY"
    report["message"] = (
        f"RTL-SDR #{target['index']} ({target['name']}) is connected and streaming IQ samples cleanly."
        if test_open
        else f"RTL-SDR #{target['index']} ({target['name']}) detected."
    )
    return report


def format_device_report(report: dict[str, Any]) -> str:
    """Format a human-readable CLI diagnostic report for RTL-SDR hardware."""
    lines = [
        "=== PY1090 RTL-SDR DEVICE DIAGNOSTICS ===",
        f"Status          : {report['status']}",
        f"librtlsdr       : {'OK' if report['librtlsdr_loaded'] else 'MISSING (' + (report['librtlsdr_error'] or '') + ')'}",
        f"Devices Found   : {report['device_count']}",
        f"Kernel Conflicts: {', '.join(report['kernel_conflicts']) if report['kernel_conflicts'] else 'None'}",
    ]
    for dev in report["devices"]:
        gains = dev.get("supported_gains_db") or []
        gain_span = f"{gains[0]}..{gains[-1]} dB ({len(gains)} steps)" if gains else "N/A"
        lines.append(
            f"  [#{dev['index']}] {dev['name']} | mfg={dev['manufacturer'] or '-'} "
            f"| prod={dev['product'] or '-'} | serial={dev['serial'] or '-'}"
        )
        if dev.get("open_ok") is not None:
            stream_s = "OK" if (dev.get("open_ok") and dev.get("read_ok")) else f"FAILED ({dev.get('open_error')})"
            lines.append(f"       Stream Test: {stream_s} | Gains: {gain_span}")

    lines.append(f"Summary         : {report['message']}")
    if report["remediation"]:
        lines.append("Recommended Actions:")
        for idx, step in enumerate(report["remediation"], start=1):
            lines.append(f"  {idx}. {step}")
    return "\n".join(lines)
