#!/bin/sh
set -e
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"
PYTHON_BIN="$(command -v python3)"
exec "$PYTHON_BIN" -m dmxflx.install --autostart --launch
