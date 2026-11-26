"""Criteria written on the server: discovery, validation, fingerprints and sync of `<criteria_dir>/<slug>/`
(docs/ARCHITECTURE-K.md §12.2.2, §12.2.6, §12.2.9).

    critlocal.discover(criteria_dir) -> list       # the folders, read and validated, no module imported
    critlocal.check(cfg, slug=None) -> list        # what `python -m appart criteria check` prints
    critlocal.sync(cfg) -> dict                    # folders -> table local_criteria of dashboard.db
    critlocal.load_module(crit, allow_code=False)  # imports evaluate.py; only customcli and jobs pass allow_code

A module is the installer's own code: it is loaded from disk only, never named by a database row, never by the
web server. Sub-lot KD fills this module.
"""
from __future__ import annotations

import re

SLUG_RE = re.compile(r"^[a-z0-9]+(_[a-z0-9]+)*$")
SLUG_MAX = 30
