"""The evaluation run of the household's criteria, both origins (docs/ARCHITECTURE-K.md §12.2.5).

    critrun.run(cfg, criterion_id=None, limit=None, retry_failed=False, dry_run=False) -> dict

1. critlocal.sync; 2. analyzers without a model on every active listing; 3. analyzers with a model within the
budgets, by priority; 4. `evaluate` of each listing whose questions are settled, then `consolidate`. Sub-lot KA
fills this module; `customcrit.run` delegates to it.
"""
from __future__ import annotations
