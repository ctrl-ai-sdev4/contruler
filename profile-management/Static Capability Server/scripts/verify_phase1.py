"""Run isolated server HTTP acceptance tests; never connects to live RDS/Core."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from test_batch import BatchTests


class MeasuredResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.measurements = {}

    def addSuccess(self, test):
        self.measurements.update(getattr(test, "metrics", {}))
        super().addSuccess(test)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "test_artifacts/phase1_contract_report.json")
    parser.add_argument("--cold-budget", type=float, default=60.0)
    parser.add_argument("--warm-budget", type=float, default=30.0)
    parser.add_argument("--p1-total-budget", type=float, default=60.0)
    parser.add_argument("--concurrent-budget", type=float, default=30.0)
    args = parser.parse_args()
    budgets = {"cold_batch_seconds": args.cold_budget, "warm_batch_seconds": args.warm_budget,
               "all_p1_hits_seconds": args.p1_total_budget, "concurrent_requests_seconds": args.concurrent_budget}
    if any(value <= 0 for value in budgets.values()):
        parser.error("Performance budgets must be positive seconds.")
    result = unittest.TextTestRunner(verbosity=2, resultclass=MeasuredResult).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(BatchTests))
    performance = {key: key in result.measurements and result.measurements[key] <= budget
                   for key, budget in budgets.items()}
    report = {"checked_at": datetime.now(timezone.utc).isoformat(),
              "scope": "server-side HTTP contract with isolated JSON repository; no live RDS",
              "external_core_integration": "PENDING_PARTNER_VALIDATION",
              "reference": "123 direct classifier outputs plus 3 pinned historical profiles; metadata SHA-256 checked",
              "tests_run": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
              "measurements": result.measurements, "local_test_budgets_seconds": budgets,
              "performance_checks": performance,
              "passed": result.wasSuccessful() and all(performance.values())}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
