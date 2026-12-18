# Contributing to Py1090

Thank you for helping make **Py1090** a better open-source Mode-S / ADS-B receiver and radar visualization suite!

## Development Setup

1. Clone the repository and ensure Python 3.11+ is available.
2. Create a virtual environment and install dev dependencies:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -e ".[dsp,dev]"
   ```
3. Run lint and tests locally before opening a pull request:
   ```bash
   ruff check src tests
   pytest -v
   # or without pytest:
   PYTHONPATH=src python3 -m unittest discover -s tests -v
   ```

## Guidelines

- Keep protocol decoders strictly aligned with ICAO Annex 10 / DO-260B specifications.
- Add unit tests in `tests/` for any new Downlink Format (DF), Type Code (TC), Comm-B BDS register, or network protocol feature.
- Keep the Web UI zero-dependency (vanilla JS + HTML5 Canvas/SVG/CSS) so it works reliably in offline and air-gapped ground stations.
- Verify the full test suite and `--help` / hardware startup before opening a pull request.
