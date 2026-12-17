"""CLI entrypoint for `py1090` / `python -m py1090`."""

from __future__ import annotations

import asyncio
import sys

from .config import parse_config
from .core.engine import Py1090Engine
from .sdr.rtlsdr_ctypes import RTLSDRNotFoundError


def main(argv: list[str] | None = None) -> int:
    cfg = parse_config(argv)

    # Default to enabling Web UI when running bare `py1090`,
    # while `--interactive` or `--raw` defaults to terminal-only unless `--web` is also passed.
    if cfg.web is None:
        cfg.web = not cfg.interactive and not cfg.raw

    engine = Py1090Engine(cfg)
    try:
        return asyncio.run(engine.run())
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
