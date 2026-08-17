"""Make the repo root importable regardless of how pytest is invoked, so
`from agent...` resolves the same way it does in evals/run_evals.py."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
