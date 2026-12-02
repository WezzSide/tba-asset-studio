#!/usr/bin/env bash
# Run all tests: engine + web server in the project environment, the desktop app on the system Python.
set -euo pipefail
cd "$(dirname "$0")"
.venv/bin/python -m unittest discover tests "$@"
/usr/bin/python3 -m unittest tests.test_app "$@"
