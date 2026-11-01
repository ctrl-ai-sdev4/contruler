#!/usr/bin/env python3
"""Validate policy data before deployment; stdout is a JSON report, no writes."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from adapter import config  # noqa: E402

try:
    import jsonschema  # noqa: F401  (adapter/validation.py가 씀)
except ImportError:
    print(json.dumps({"valid": False, "error": "jsonschema 필요: pip install -r requirements.txt"},
                     ensure_ascii=False), file=sys.stderr)
    raise SystemExit(2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core", type=Path, default=ROOT / "data/core-0.1.0.json")
    parser.add_argument("--enterprise", type=Path)
    parser.add_argument("--show-effective", action="store_true")
    args = parser.parse_args(argv)
    try:
        core = config.load(args.core)
        enterprise = config.load(args.enterprise) if args.enterprise is not None else None
        report = config.inspect_policy(core, enterprise)
    except OSError as exc:
        print(json.dumps({"valid": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    except (ValueError, UnicodeError) as exc:
        print(json.dumps({"valid": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    if not args.show_effective:
        del report["effective_policy"]
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
