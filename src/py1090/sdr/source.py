"""IQ sample sources: RTL-SDR (ctypes or rtl_sdr subprocess) and IQ file playback."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Iterator

from ..config import Config
from .rtlsdr_ctypes import RTLSDRCommandError, RTLSDRDevice, RTLSDRNotFoundError


class BaseIQSource(ABC):
    """Abstract stream of raw IQ byte chunks."""

    def request_stop(self) -> None:
        """Signal the reader loop to stop without closing active handles mid-read."""
        self._stopped = True

    @abstractmethod
    def chunks(self, chunk_size: int = 262_144) -> Iterator[bytes]:
        """Yield raw IQ byte buffers until EOF or stopped."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying device or file handle."""

    @property
    def description(self) -> str:
        return self.__class__.__name__


class RTLSDRSource(BaseIQSource):
    """Streams live IQ samples directly from librtlsdr via ctypes."""

    def __init__(
        self,
        device_index: int = 0,
        freq: int = 1_090_000_000,
        sample_rate: int = 2_000_000,
        gain_db: float = -10.0,
        enable_agc: bool = False,
        ppm: int = 0,
    ) -> None:
        self._dev = RTLSDRDevice(
            device_index=device_index,
            center_freq=freq,
            sample_rate=sample_rate,
            gain_db=gain_db,
            enable_agc=enable_agc,
            ppm=ppm,
        )
        self._stopped = False

    @property
    def description(self) -> str:
        gain_str = "auto" if self._dev.applied_gain_db is None else f"{self._dev.applied_gain_db:.1f}dB"
        return f"RTL-SDR #{self._dev.device_index} (ctypes, gain={gain_str})"

    def chunks(self, chunk_size: int = 262_144) -> Iterator[bytes]:
        while not self._stopped:
            yield self._dev.read_sync(chunk_size)

    def read_chunk(self, chunk_size: int = 262_144) -> bytes:
        return self._dev.read_sync(chunk_size)

    def reconfigure(
        self,
        freq: int,
        sample_rate: int,
        gain_db: float = 49.6,
        enable_agc: bool = False,
        ppm: int = 0,
    ) -> None:
        self._dev.reconfigure(freq, sample_rate, gain_db, enable_agc, ppm)

    def close(self) -> None:
        self._stopped = True
        self._dev.close()

    def __del__(self) -> None:
        pass


class RTLSubprocessSource(BaseIQSource):
    """Streams live UC8 IQ samples from the `rtl_sdr` CLI binary."""

    def __init__(
        self,
        device_index: int = 0,
        freq: int = 1_090_000_000,
        sample_rate: int = 2_000_000,
        gain_db: float = -10.0,
        ppm: int = 0,
    ) -> None:
        exe = shutil.which("rtl_sdr")
        if not exe:
            raise RTLSDRNotFoundError("`rtl_sdr` binary not found in PATH.")

        cmd = [
            exe,
            "-d", str(device_index),
            "-f", str(freq),
            "-s", str(sample_rate),
        ]
        if gain_db > -10.0:
            cmd.extend(["-g", str(gain_db)])
        if ppm != 0:
            cmd.extend(["-p", str(ppm)])
        cmd.append("-")

        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self._stopped = False

    @property
    def description(self) -> str:
        return "RTL-SDR (rtl_sdr subprocess)"

    def chunks(self, chunk_size: int = 262_144) -> Iterator[bytes]:
        assert self._proc.stdout is not None
        while not self._stopped:
            data = self._proc.stdout.read(chunk_size)
            if not data:
                break
            yield data

    def close(self) -> None:
        self._stopped = True
        if self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()


class IQFileSource(BaseIQSource):
    """Reads IQ samples from a file or stdin ('-'), with optional real-time throttling."""

    def __init__(
        self,
        path: str,
        sample_rate: int = 2_000_000,
        iformat: str = "UC8",
        throttle: bool = False,
    ) -> None:
        self.path = path
        self.sample_rate = sample_rate
        self.iformat = iformat
        self.throttle = throttle
        self._bytes_per_sample = 2 if iformat == "UC8" else 4
        self._stopped = False
        if path == "-":
            self._fh = sys.stdin.buffer
            self._owns_fh = False
        else:
            p = Path(path)
            if not p.exists():
                raise FileNotFoundError(f"IQ input file not found: {path}")
            self._fh = p.open("rb")
            self._owns_fh = True

    @property
    def description(self) -> str:
        return f"IQ File ({self.path}, {self.iformat})"

    def chunks(self, chunk_size: int = 262_144) -> Iterator[bytes]:
        bytes_per_sec = self.sample_rate * self._bytes_per_sample
        start = time.monotonic()
        total_bytes = 0
        while not self._stopped:
            data = self._fh.read(chunk_size)
            if not data:
                break
            total_bytes += len(data)
            if self.throttle and bytes_per_sec > 0:
                target_elapsed = total_bytes / bytes_per_sec
                actual = time.monotonic() - start
                if target_elapsed > actual:
                    time.sleep(target_elapsed - actual)
            yield data

    def close(self) -> None:
        self._stopped = True
        if self._owns_fh:
            self._fh.close()


def create_iq_source(
    cfg: Config,
    *,
    device_index: int | None = None,
    freq: int | None = None,
    sample_rate: int | None = None,
    gain_db: float | None = None,
    ppm: int | None = None,
    ifile: str | None = None,
) -> BaseIQSource:
    """Instantiate an IQ source using explicit overrides or Config defaults."""
    target_ifile = ifile if ifile is not None else cfg.ifile
    target_sr = sample_rate if sample_rate is not None else cfg.sample_rate
    target_freq = freq if freq is not None else cfg.freq
    target_idx = device_index if device_index is not None else cfg.device_index
    target_gain = gain_db if gain_db is not None else cfg.gain
    target_ppm = ppm if ppm is not None else cfg.ppm

    if target_ifile:
        return IQFileSource(
            path=target_ifile,
            sample_rate=target_sr,
            iformat=cfg.iformat,
            throttle=cfg.throttle,
        )

    backend = cfg.sdr_backend
    if backend in ("auto", "ctypes"):
        try:
            return RTLSDRSource(
                device_index=target_idx,
                freq=target_freq,
                sample_rate=target_sr,
                gain_db=target_gain,
                enable_agc=cfg.enable_agc,
                ppm=target_ppm,
            )
        except RTLSDRCommandError:
            raise
        except Exception:
            if backend == "ctypes":
                raise

    return RTLSubprocessSource(
        device_index=target_idx,
        freq=target_freq,
        sample_rate=target_sr,
        gain_db=target_gain,
        ppm=target_ppm,
    )
