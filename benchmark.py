#!/usr/bin/env python3
"""Convenience entry point: run the 128-layer / 600k-piece performance gate."""
import sys

from fabric_nesting.cli import main

if __name__ == "__main__":
    sys.exit(main(["bench", *sys.argv[1:]]))
