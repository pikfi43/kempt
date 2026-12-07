"""Executable module entrypoint for `python -m kempt`."""

import sys

from kempt.cli.app import main

if __name__ == "__main__":
    if getattr(sys, "frozen", False):
        for stream in (sys.stdout, sys.stderr):
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="backslashreplace", newline="\n")
    if getattr(sys, "frozen", False) and len(sys.argv) == 1:
        sys.argv.append("gui")
    sys.exit(main())
