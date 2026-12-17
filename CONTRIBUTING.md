# Contributing to Py1090

Thank you for helping make **Py1090** a better open-source Mode-S / ADS-B receiver and radar visualization suite!

## Development Setup

1. Clone the repository and ensure Python 3.11+ is available.
2. Run tests locally with:
   ```bash
   PYTHONPATH=src python3 -m unittest discover -s tests -v
   ```
   Or using `pytest` if installed.

## Guidelines

- Keep protocol decoders strictly aligned with ICAO Annex 10 / DO-260B specifications.
- Add unit tests in `tests/` for any new Downlink Format (DF), Type Code (TC), Comm-B BDS register, or network protocol feature.
- Keep the Web UI zero-dependency (vanilla JS + HTML5 Canvas/SVG/CSS) so it works reliably in offline and air-gapped ground stations.
- Verify the full test suite and `--help` / hardware startup before opening a pull request.
