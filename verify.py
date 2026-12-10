#!/usr/bin/env python3
"""Convenience entry point: run the three-way correctness verification."""
import sys

from fabric_nesting.cli import main

if __name__ == "__main__":
    sys.exit(main(["verify", *sys.argv[1:]]))
