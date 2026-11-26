"""`python -m appart setup status [--json] [--online]`: where the installation stands, step by step
(docs/ARCHITECTURE-K.md §12.3). Read only; no network request without --online. Exit code 0 when nothing is
missing, 1 otherwise, 2 when affut.toml is invalid. Sub-lot KC fills this module.
"""
from __future__ import annotations

import argparse
import sys


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="appart setup", description=__doc__)
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="action", required=True)
    p = sub.add_parser("status", help="state of the installation, step by step")
    p.add_argument("--json", action="store_true")
    p.add_argument("--online", action="store_true")
    ap.parse_args(sys.argv[1:] if argv is None else argv)
    print("setup status: not available yet", file=sys.stderr)
    return 1
