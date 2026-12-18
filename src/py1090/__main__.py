"""CLI entrypoint for `py1090` / `python -m py1090`."""

from __future__ import annotations

import asyncio
import sys

from .config import parse_config
from .core.engine import Py1090Engine
from .sdr.diagnostics import format_device_report, probe_rtlsdr_environment
from .sdr.rtlsdr_ctypes import RTLSDRCommandError, RTLSDRNotFoundError


def main(argv: list[str] | None = None) -> int:
    cfg = parse_config(argv)

    if cfg.device_status:
        report = probe_rtlsdr_environment(device_index=cfg.device_index, test_open=True)
        print(format_device_report(report))
        return 0 if report["ready"] else 1

    # Default to enabling Web UI when running bare `py1090`,
    # while `--interactive` or `--raw` defaults to terminal-only unless `--web` is also passed.
    if cfg.web is None:
        cfg.web = not cfg.interactive and not cfg.raw

    engine = Py1090Engine(cfg)
    try:
        return asyncio.run(engine.run())
    except RTLSDRCommandError as exc:
        msg = str(exc)
        print(f"[py1090] RTL-SDR device error: {msg}", file=sys.stderr)
        if "code -3" in msg:
            print(
                "USB permission denied (usb_open error -3). Install udev rules & reload:\n"
                "  printf 'SUBSYSTEM==\"usb\", ATTRS{idVendor}==\"0bda\", ATTRS{idProduct}==\"2838\", GROUP=\"plugdev\", MODE=\"0666\"\\n"
                "SUBSYSTEM==\"usb\", ATTRS{idVendor}==\"0bda\", ATTRS{idProduct}==\"2832\", GROUP=\"plugdev\", MODE=\"0666\"\\n' "
                "| sudo tee /etc/udev/rules.d/20-rtlsdr.rules\n"
                "  sudo udevadm control --reload-rules && sudo udevadm trigger\n"
                "Then unplug and replug the RTL-SDR dongle (or run `py1090 --device-status`).",
                file=sys.stderr,
            )
        else:
            print("Run `py1090 --device-status` for driver & USB diagnostics.", file=sys.stderr)
        return 1
    except RTLSDRNotFoundError as exc:
        print(
            f"[py1090] {exc}\n"
            "Ensure an RTL-SDR USB dongle is connected and librtlsdr permissions (udev rules) are configured.\n"
            "You can also replay an IQ capture (`--ifile capture.bin`) or run network-only (`--net-only`).",
            file=sys.stderr,
        )
        return 1
    except OSError as exc:
        print(
            f"[py1090] Network/device error: {exc}\n"
            "If port 8080 is already in use, specify a different port with `--web-port 8090`.",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
