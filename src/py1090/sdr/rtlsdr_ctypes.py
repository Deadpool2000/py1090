"""Direct ctypes wrapper for librtlsdr (RTL2832U / R820T / E4000)."""

from __future__ import annotations

import ctypes
import ctypes.util
from dataclasses import dataclass
from typing import Callable


class RTLSDRNotFoundError(RuntimeError):
    """Raised when librtlsdr cannot be loaded or no RTL-SDR device is connected."""


class RTLSDRCommandError(RuntimeError):
    """Raised when a librtlsdr API call returns a non-zero status code."""


@dataclass(frozen=True)
class RTLSDRDeviceInfo:
    index: int
    name: str
    manufacturer: str = ""
    product: str = ""
    serial: str = ""


_LIB_CANDIDATES = (
    "librtlsdr.so.2",
    "librtlsdr.so.0",
    "librtlsdr.so",
    "librtlsdr.dylib",
    "rtlsdr.dll",
)

_ASYNC_CB_TYPE = ctypes.CFUNCTYPE(
    None,
    ctypes.POINTER(ctypes.c_ubyte),
    ctypes.c_uint32,
    ctypes.c_void_p,
)


def load_librtlsdr() -> ctypes.CDLL:
    """Locate and load librtlsdr shared library with typed signatures."""
    lib: ctypes.CDLL | None = None
    for candidate in _LIB_CANDIDATES:
        try:
            lib = ctypes.CDLL(candidate)
            break
        except OSError:
            continue

    if lib is None:
        found = ctypes.util.find_library("rtlsdr")
        if found:
            try:
                lib = ctypes.CDLL(found)
            except OSError:
                lib = None

    if lib is None:
        raise RTLSDRNotFoundError(
            "Could not load librtlsdr shared library. Install rtl-sdr / librtlsdr2."
        )

    c_void_p = ctypes.c_void_p
    c_int = ctypes.c_int
    c_uint32 = ctypes.c_uint32
    c_char_p = ctypes.c_char_p
    c_ubyte_p = ctypes.POINTER(ctypes.c_ubyte)

    lib.rtlsdr_get_device_count.argtypes = []
    lib.rtlsdr_get_device_count.restype = c_uint32

    lib.rtlsdr_get_device_name.argtypes = [c_uint32]
    lib.rtlsdr_get_device_name.restype = c_char_p

    lib.rtlsdr_get_device_usb_strings.argtypes = [c_uint32, c_char_p, c_char_p, c_char_p]
    lib.rtlsdr_get_device_usb_strings.restype = c_int

    lib.rtlsdr_open.argtypes = [ctypes.POINTER(c_void_p), c_uint32]
    lib.rtlsdr_open.restype = c_int

    lib.rtlsdr_close.argtypes = [c_void_p]
    lib.rtlsdr_close.restype = c_int

    lib.rtlsdr_set_center_freq.argtypes = [c_void_p, c_uint32]
    lib.rtlsdr_set_center_freq.restype = c_int

    lib.rtlsdr_get_center_freq.argtypes = [c_void_p]
    lib.rtlsdr_get_center_freq.restype = c_uint32

    lib.rtlsdr_set_sample_rate.argtypes = [c_void_p, c_uint32]
    lib.rtlsdr_set_sample_rate.restype = c_int

    lib.rtlsdr_get_sample_rate.argtypes = [c_void_p]
    lib.rtlsdr_get_sample_rate.restype = c_uint32

    lib.rtlsdr_set_tuner_gain_mode.argtypes = [c_void_p, c_int]
    lib.rtlsdr_set_tuner_gain_mode.restype = c_int

    lib.rtlsdr_get_tuner_gains.argtypes = [c_void_p, ctypes.POINTER(c_int)]
    lib.rtlsdr_get_tuner_gains.restype = c_int

    lib.rtlsdr_set_tuner_gain.argtypes = [c_void_p, c_int]
    lib.rtlsdr_set_tuner_gain.restype = c_int

    lib.rtlsdr_get_tuner_gain.argtypes = [c_void_p]
    lib.rtlsdr_get_tuner_gain.restype = c_int

    lib.rtlsdr_set_agc_mode.argtypes = [c_void_p, c_int]
    lib.rtlsdr_set_agc_mode.restype = c_int

    lib.rtlsdr_set_freq_correction.argtypes = [c_void_p, c_int]
    lib.rtlsdr_set_freq_correction.restype = c_int

    lib.rtlsdr_reset_buffer.argtypes = [c_void_p]
    lib.rtlsdr_reset_buffer.restype = c_int

    lib.rtlsdr_read_sync.argtypes = [c_void_p, c_void_p, c_int, ctypes.POINTER(c_int)]
    lib.rtlsdr_read_sync.restype = c_int

    lib.rtlsdr_read_async.argtypes = [c_void_p, _ASYNC_CB_TYPE, c_void_p, c_uint32, c_uint32]
    lib.rtlsdr_read_async.restype = c_int

    lib.rtlsdr_cancel_async.argtypes = [c_void_p]
    lib.rtlsdr_cancel_async.restype = c_int

    return lib


def list_rtlsdr_devices() -> list[RTLSDRDeviceInfo]:
    """Enumerate attached RTL-SDR USB devices."""
    lib = load_librtlsdr()
    count = int(lib.rtlsdr_get_device_count())
    devices: list[RTLSDRDeviceInfo] = []
    for idx in range(count):
        raw_name = lib.rtlsdr_get_device_name(idx)
        name = raw_name.decode("utf-8", errors="replace") if raw_name else f"RTL-SDR #{idx}"
        mfg = ctypes.create_string_buffer(256)
        prod = ctypes.create_string_buffer(256)
        serial = ctypes.create_string_buffer(256)
        rc = lib.rtlsdr_get_device_usb_strings(idx, mfg, prod, serial)
        if rc == 0:
            devices.append(
                RTLSDRDeviceInfo(
                    index=idx,
                    name=name,
                    manufacturer=mfg.value.decode("utf-8", errors="replace"),
                    product=prod.value.decode("utf-8", errors="replace"),
                    serial=serial.value.decode("utf-8", errors="replace"),
                )
            )
        else:
            devices.append(RTLSDRDeviceInfo(index=idx, name=name))
    return devices


class RTLSDRDevice:
    """Managed RTL-SDR device handle using librtlsdr."""

    def __init__(
        self,
        device_index: int = 0,
        center_freq: int = 1_090_000_000,
        sample_rate: int = 2_000_000,
        gain_db: float = -10.0,
        enable_agc: bool = False,
        ppm: int = 0,
    ) -> None:
        self._lib = load_librtlsdr()
        count = int(self._lib.rtlsdr_get_device_count())
        if count == 0:
            raise RTLSDRNotFoundError("No RTL-SDR USB devices detected.")
        if device_index < 0 or device_index >= count:
            raise RTLSDRNotFoundError(
                f"RTL-SDR device index {device_index} out of range (found {count})."
            )

        self._dev = ctypes.c_void_p()
        rc = self._lib.rtlsdr_open(ctypes.byref(self._dev), device_index)
        if rc != 0 or not self._dev:
            raise RTLSDRCommandError(f"rtlsdr_open({device_index}) failed with code {rc}")

        self.device_index = device_index
        self.applied_gain_db: float | None = None

        try:
            self._configure(center_freq, sample_rate, gain_db, enable_agc, ppm)
        except Exception:
            self.close()
            raise

    def _check(self, rc: int, op: str) -> None:
        if rc != 0:
            raise RTLSDRCommandError(f"{op} failed with error code {rc}")

    def _configure(
        self,
        center_freq: int,
        sample_rate: int,
        gain_db: float,
        enable_agc: bool,
        ppm: int,
    ) -> None:
        if ppm != 0:
            # librtlsdr may return -2 if correction is already 0 or unsupported; allow non-fatal
            self._lib.rtlsdr_set_freq_correction(self._dev, int(ppm))

        if gain_db <= -10.0:
            # Auto gain mode
            self._check(self._lib.rtlsdr_set_tuner_gain_mode(self._dev, 0), "set_tuner_gain_mode(auto)")
            self.applied_gain_db = None
        else:
            self._check(self._lib.rtlsdr_set_tuner_gain_mode(self._dev, 1), "set_tuner_gain_mode(manual)")
            gains = self.get_supported_gains_tenths()
            target_tenths = int(round(gain_db * 10.0))
            chosen = min(gains, key=lambda g: abs(g - target_tenths)) if gains else target_tenths
            self._check(self._lib.rtlsdr_set_tuner_gain(self._dev, chosen), "set_tuner_gain")
            self.applied_gain_db = chosen / 10.0

        self._check(self._lib.rtlsdr_set_agc_mode(self._dev, 1 if enable_agc else 0), "set_agc_mode")
        self._check(self._lib.rtlsdr_set_sample_rate(self._dev, int(sample_rate)), "set_sample_rate")
        self._check(self._lib.rtlsdr_set_center_freq(self._dev, int(center_freq)), "set_center_freq")
        self._check(self._lib.rtlsdr_reset_buffer(self._dev), "reset_buffer")

    def reconfigure(
        self,
        center_freq: int,
        sample_rate: int,
        gain_db: float = 49.6,
        enable_agc: bool = False,
        ppm: int = 0,
    ) -> None:
        """Retune center frequency, sample rate, and gain on an open device."""
        self._configure(center_freq, sample_rate, gain_db, enable_agc, ppm)

    def get_supported_gains_tenths(self) -> list[int]:
        count = int(self._lib.rtlsdr_get_tuner_gains(self._dev, None))
        if count <= 0:
            return []
        arr = (ctypes.c_int * count)()
        got = int(self._lib.rtlsdr_get_tuner_gains(self._dev, arr))
        return [int(arr[i]) for i in range(max(0, got))]

    def read_sync(self, num_bytes: int = 262_144) -> bytes:
        buf = (ctypes.c_ubyte * num_bytes)()
        n_read = ctypes.c_int(0)
        rc = self._lib.rtlsdr_read_sync(self._dev, buf, num_bytes, ctypes.byref(n_read))
        if rc != 0:
            raise RTLSDRCommandError(f"rtlsdr_read_sync failed with code {rc}")
        return bytes(buf[: n_read.value])

    def read_async(self, callback: Callable[[bytes], None], buf_num: int = 16, buf_len: int = 262_144) -> None:
        def _cb(ptr: ctypes.POINTER(ctypes.c_ubyte), length: int, _ctx: ctypes.c_void_p) -> None:
            data = ctypes.string_at(ptr, length)
            callback(data)

        cb_ref = _ASYNC_CB_TYPE(_cb)
        rc = self._lib.rtlsdr_read_async(self._dev, cb_ref, None, buf_num, buf_len)
        if rc != 0:
            raise RTLSDRCommandError(f"rtlsdr_read_async exited with code {rc}")

    def cancel_async(self) -> None:
        if self._dev:
            self._lib.rtlsdr_cancel_async(self._dev)

    def close(self) -> None:
        if getattr(self, "_dev", None):
            self._lib.rtlsdr_close(self._dev)
            self._dev = ctypes.c_void_p()

    def __enter__(self) -> "RTLSDRDevice":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
