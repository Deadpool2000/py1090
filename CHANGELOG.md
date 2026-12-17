# Changelog

## 0.1.0 (2026-12-15)
- Initial open-source release of **Py1090**.
- Added `librtlsdr` `ctypes` wrapper, `rtl_sdr` subprocess source, and `UC8`/`SC16`/`SC16Q11` IQ file playback.
- Added 2.0/2.4 MSPS Mode-S & Mode-A/C IQ demodulator with LUT magnitude and optional NumPy acceleration.
- Added CRC-24 verifier with 1-bit and optional 2-bit syndrome error correction.
- Added Mode-S DF0/4/5/11/16/17/18/20/21 decoder, CPR global/local position resolver, and CPA conflict detector.
- Added TCP network hub (30001/30002 AVR, 30003 SBS-1, 30004/30104/30005 Beast), atomic `--write-json`, Rich Tactical TUI, and Military Radar Web UI over WebSockets.
