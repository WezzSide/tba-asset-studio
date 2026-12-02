#!/usr/bin/env bash
# Start the label studio in the browser.
cd "$(dirname "$0")" && exec .venv/bin/python studio.py "$@"
