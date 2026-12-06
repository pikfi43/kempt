"""Executable module entrypoint for `python -m kempt`."""

import sys

from kempt.cli.app import main

if __name__ == "__main__":
    sys.exit(main())
