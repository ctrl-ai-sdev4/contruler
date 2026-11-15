"""Initialize an empty local OPA, or verify an already matching policy set.

Existing different policies are never overwritten. Use a fresh/recreated OPA
when deploying a changed ruleset; mounted rules in Docker Compose are preferred.
"""
from pathlib import Path
import argparse
import sys
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import opa_http


def load(url, policy_dir=ROOT / "policy"):
    opa_http.health(url, timeout=5)
    existing = opa_http.request(url, "/v1/policies", timeout=10)
    if existing.get("result"):
        opa_http.verify_rules(url, policy_dir, timeout=10)
        return "Matching rules already loaded; no changes made."
    pending = {p.relative_to(policy_dir).as_posix(): p.read_bytes()
               for p in sorted(policy_dir.rglob("*.rego"))}
    loaded, failures = [], {}
    while pending:
        progress = False
        for name, raw in list(pending.items()):
            try:
                opa_http.request(url, "/v1/policies/" + quote("ctrlai-local/" + name, safe=""),
                                 method="PUT", raw=raw, timeout=10)
            except opa_http.HttpFailure as exc:
                failures[name] = str(exc)
                continue
            del pending[name]
            loaded.append(name)
            progress = True
        if not progress:
            # This tool only writes into an EMPTY server. Roll back exactly
            # those modules created by this invocation, dependents first.
            for name in reversed(loaded):
                opa_http.request(url, "/v1/policies/" + quote("ctrlai-local/" + name, safe=""),
                                 method="DELETE", timeout=10)
            raise opa_http.HttpFailure("Rule loading failed (rolled back): " + ", ".join(sorted(pending)))
    opa_http.verify_rules(url, policy_dir, timeout=10)
    return f"Loaded and verified {len(loaded)} Rego modules. No shared policy settings were written."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8181")
    args = parser.parse_args()
    try:
        print(load(args.url))
    except opa_http.HttpFailure as exc:
        parser.exit(1, str(exc) + "\n")
