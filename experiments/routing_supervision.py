"""Build and verify the routing supervision dataset.

Examples
--------
Run three candidate model configurations on a family-balanced pilot set::

    python experiments/routing_supervision.py run \\
        --cases T02,T03,T05,T06,T09,T12,T16,T19,T24,T26 \\
        --configs low,medium,high --delay 2 --batch-id supervision-v1

Build the versioned dataset from the raw run ledger::

    python experiments/routing_supervision.py build \\
        --version routing-supervision-v1 \\
        --observations experiments/supervision/raw_runs.jsonl

Verify the stored dataset (leakage, feature schema and grouped splits)::

    python experiments/routing_supervision.py verify \\
        --dataset experiments/supervision/datasets/routing-supervision-v1
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from routing.supervision.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
