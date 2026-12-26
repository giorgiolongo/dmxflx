#!/usr/bin/env python3
"""No-console Windows launcher (double-click to start DMXFLX in the system tray)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dmxflx.tray import main

if __name__ == "__main__":
    sys.exit(main())
