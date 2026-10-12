#!/usr/bin/env python3
"""ARSF canonical artifact 07 -- Evidence / Bel-Pl-Ignorance Report.

A THIN WRAPPER. Every line of work is in `src/`: `evaluation_core_collector`
runs the trajectories once against the public Evaluation Core,
`artifact_views.artifact_07` projects this artifact out of that one run, and
`canonical_formatter` renders it. Nothing is computed here and nothing is
copied from the other twelve scripts.

    python 07_evidence_report.py                 the default scenarios, human-readable
    python 07_evidence_report.py --format json   the canonical JSON
    python 07_evidence_report.py --help          prints this and evaluates NOTHING
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.canonical_cli import main   # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(7, sys.argv[1:]))
