"""Entry point for `python3 -m dmxflx` (starts the Art-Net -> FLX10 DMX bridge)."""

import sys

from .bridge import main

if __name__ == "__main__":
    sys.exit(main())
