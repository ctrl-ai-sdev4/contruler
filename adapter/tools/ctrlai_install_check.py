#!/usr/bin/env python3
"""CTRL+AI Adapter install check for one Hermes installation (2026-11-12). Standard library only
(PyYAML is used when present to read config.yaml; run it with Hermes' own Python for that).

    python3 adapter/tools/ctrlai_install_check.py --hermes-home "$(dirname "$(hermes config path)")" \
        [--hermes-src ~/.hermes/hermes-agent] [--expect-mcp notion google_workspace] [--check-server] [--json out.json]

Read-only. It never prints a token value, never edits a file and calls no Tool. Checks:
  H1 home          the Hermes home given (and a sticky non-default profile that would make it the wrong one)
  H2 source        Hermes source root, git HEAD = d923a5eb (v0.22.2)
  H3 patch         the five verified Host files: ORIGINAL / PATCHED / OTHER / MISSING (sha256)
  P1 plugin files  <home>/plugins/ctrlai_adapter/ = this repository's adapter/hermes_plugin/ctrlai_adapter/
  C1 enabled       plugins.enabled has ctrlai_adapter (and plugins.disabled does not)
  C2 settings      guard_control, ARSF URL (scheme/host only), control/result tokens SET and distinct,
                   built-in agent id / tool list, receipt directory
  M1 MCP names     the Hermes MCP server names = the SPS source ids the operator gave (--expect-mcp)
  S1 server        (--check-server) GET /healthz and /readyz of the configured ARSF URL (no token)
Exit 0: no FAIL; 1: at least one FAIL; 2: usage.
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERMES_COMMIT = "d923a5eb487a17c0a68801bba9ef0f56c81040a8"
# Exact LF-normalized Host bundle reviewed at this adapter repository revision.
# Evidence: Registry/async/MCP boundary tests 154 PASS; full Adapter regression
# 1047 PASS, 299 SKIP, only the obsolete H3 manifest failed. Hashes attest these
# reviewed bytes, not security properties by themselves. No legacy partial bundle is supported.
HOST_SOURCE_COMMIT = "45185725c7700c2d8f49f5f12edc56d588d51ab4"
PATCH_FILES = {
    "model_tools.py": "a84868f3a95fbc661976b13a45bbe2cfe9d4d6af1c1cb45c28ae1aa9f3fa5947",
    "agent/tool_executor.py": "f610a4cc79de8400fe7be9a4296b7636417695258599c235c35bf918abbf23e7",
    "agent/agent_runtime_helpers.py": "53bedfc3343044c128837d6867c2b96f99cc29b58a84c680f9fb5c65c5b1fa23",
    "tools/registry.py": "394a814ddd2beb2124c98d71cf7d3243fcd93e79a5f011535180114db67b1624",
    "agent/inline_tool_executors.py": "f107cd0f16ffa05cb67f508a0447c9c2f5598a0851f4c0f0f0dc1fc2711126e3",
}
# Diagnostic identification only, NEVER an accepted bundle. Original bytes of the
# other two files have not been authenticated here and are reported as OTHER.
ORIGINAL_FILES = {
    "model_tools.py": "fbb40d0058e3edd6c4e1608b8db9e922aaf38d2c9d0438c3811c6d6b01b45340",
    "agent/tool_executor.py": "6a24abd8bb5dfa518f215782eaace3aabf4b0c3c869d93856513604db6d4ac5c",
    "agent/agent_runtime_helpers.py": "295bd0adcb698ddeb87966f77a79ef1c8016702641db401bfe692ffb63e0dd49",
}

PLUGIN = "ctrlai_adapter"
REPO_PLUGIN = Path(__file__).resolve().parents[1] / "hermes_plugin" / PLUGIN


class Report:
    def __init__(self):
        self.items = []

    def add(self, check, level, message, **data):
        self.items.append({"check": check, "level": level, "message": message, **data})

    @property
    def failed(self):
        return any(i["level"] == "FAIL" for i in self.items)


def sha(path: Path, normalize=False) -> str:
    raw = path.read_bytes()
    if normalize:
        raw = raw.replace(b"\r\n", b"\n")
    return hashlib.sha256(raw).hexdigest()


def git_head(src: Path) -> str | None:
    git = src / ".git"
    try:
        if git.is_file():                                  # worktree: "gitdir: <path>"
            git = (src / git.read_text().split(":", 1)[1].strip()).resolve()
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head
        ref = head.split(":", 1)[1].strip()
        if (git / ref).is_file():
            return (git / ref).read_text().strip()
        packed = git / "packed-refs"
        if packed.is_file():
            for line in packed.read_text().splitlines():
                if line.endswith(" " + ref):
                    return line.split(" ", 1)[0]
    except OSError:
        return None
    return None


def load_config(home: Path):
    path = home / "config.yaml"
    if not path.is_file():
        return None, "no config.yaml"
    try:
        import yaml  # type: ignore
    except ImportError:
        return None, "PyYAML not available (run with Hermes' own Python)"
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}, None
    except Exception as exc:
        return None, f"config.yaml not readable as YAML ({type(exc).__name__})"


def check_home(r: Report, home: Path):
    if not home.is_dir():
        r.add("H1", "FAIL", f"Hermes home {home} does not exist")
        return
    r.add("H1", "PASS", f"Hermes home {home}")
    active = home / "active_profile"
    if active.is_file() and home.parent.name != "profiles":
        name = active.read_text(encoding="utf-8").strip()
        if name and name != "default":
            r.add("H1", "WARN", f"sticky profile '{name}' is active: `hermes` uses {home / 'profiles' / name} "
                  "unless HERMES_HOME is set. Pass the home printed by `hermes config path`.")


def check_source(r: Report, src: Path):
    if not (src / "model_tools.py").is_file():
        r.add("H2", "FAIL", f"no Hermes source at {src} (pass --hermes-src)")
        return False
    head = git_head(src)
    if head == HERMES_COMMIT:
        r.add("H2", "PASS", f"Hermes source {src} at {head[:8]} (v0.22.2)")
    elif head is None:
        r.add("H2", "WARN", f"Hermes source {src}: git HEAD not readable; the patch hashes below decide")
    else:
        r.add("H2", "FAIL", f"Hermes source at {head[:8]}, supported is {HERMES_COMMIT[:8]} (v0.22.2)")
    return True


def check_patch(r: Report, src: Path):
    states, actual = {}, {}
    for rel, patched in PATCH_FILES.items():
        path = src / rel
        if not path.is_file():
            states[rel], actual[rel] = "MISSING", None
            continue
        try:
            digest = sha(path, normalize=True)
        except OSError:
            states[rel], actual[rel] = "OTHER", None
            continue
        actual[rel] = digest
        states[rel] = ("PATCHED" if digest == patched else
                       "ORIGINAL" if digest == ORIGINAL_FILES.get(rel) else "OTHER")
    matched = all(state == "PATCHED" for state in states.values())
    r.add("H3", "PASS" if matched else "FAIL",
          ("all five Host files match verified bundle " + HOST_SOURCE_COMMIT[:8]) if matched else
          "Host bundle is original, mixed, missing or changed (OTHER): keep Hermes stopped; verify the complete bundle",
          files=states, sha256=actual, source_commit=HOST_SOURCE_COMMIT)


def check_plugin(r: Report, home: Path):
    dst = home / "plugins" / PLUGIN
    if not (dst / "plugin.yaml").is_file():
        r.add("P1", "FAIL", f"no plugin at {dst} (plugin.yaml missing)")
        return
    expected = {p.name for p in REPO_PLUGIN.iterdir() if p.suffix in (".py", ".yaml")}
    present = {p.name for p in dst.iterdir() if p.suffix in (".py", ".yaml")}
    missing, extra = sorted(expected - present), sorted(present - expected)
    differ = sorted(n for n in expected & present
                    if sha(dst / n, normalize=True) != sha(REPO_PLUGIN / n, normalize=True))
    crlf = sorted(n for n in present & expected if b"\r\n" in (dst / n).read_bytes())
    if missing or differ:
        r.add("P1", "FAIL", f"installed plugin differs from this repository ({dst})",
              missing=missing, differ=differ, extra=extra)
    else:
        r.add("P1", "PASS", f"{len(expected)} plugin files at {dst} equal this repository", extra=extra)
    if crlf:
        r.add("P1", "WARN", "installed files have CRLF line ends (copied from a Windows checkout); "
              "Python accepts them, but byte hashes differ from the release", files=crlf)


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_config(r: Report, cfg: dict, expect_mcp: list[str]):
    plugins = cfg.get("plugins") or {}
    enabled = plugins.get("enabled") or []
    disabled = plugins.get("disabled") or []
    if PLUGIN in disabled:
        r.add("C1", "FAIL", "ctrlai_adapter is in plugins.disabled")
    elif PLUGIN in enabled:
        r.add("C1", "PASS", "ctrlai_adapter is enabled")
    else:
        r.add("C1", "FAIL", "ctrlai_adapter is not in plugins.enabled (`hermes plugins enable ctrlai_adapter`)")
    s = (((plugins.get("entries") or {}).get(PLUGIN) or {}).get("settings") or {})
    mode = s.get("ctrlai_execution_mode")
    r.add("C2", "PASS" if mode == "guard_control" else "FAIL", f"ctrlai_execution_mode = {mode!r}")
    url = s.get("ctrlai_arsf_url")
    if not isinstance(url, str) or not url:
        r.add("C2", "FAIL", "ctrlai_arsf_url is not set")
    else:
        u = urllib.parse.urlsplit(url)
        if u.scheme == "https" or (u.scheme == "http" and _loopback(u.hostname or "")):
            r.add("C2", "PASS", f"ctrlai_arsf_url {u.scheme}://{u.hostname}:{u.port or ''}")
        else:
            r.add("C2", "FAIL", f"ctrlai_arsf_url {u.scheme}://{u.hostname}: plain HTTP only to loopback "
                  "(use the operator's HTTPS address or a tunnel to 127.0.0.1)")
    tokens = {k: s.get(k) for k in ("ctrlai_control_token", "ctrlai_result_token")}
    for k, v in tokens.items():
        ok = isinstance(v, str) and v.strip() and v.isascii() and not any(c.isspace() for c in v)
        r.add("C2", "PASS" if ok else "FAIL", f"{k} {'SET' if ok else 'missing or malformed'}")
    if all(isinstance(v, str) for v in tokens.values()) and tokens["ctrlai_control_token"] == tokens["ctrlai_result_token"]:
        r.add("C2", "FAIL", "control and result tokens are the same value (they must differ)")
    agent = s.get("ctrlai_builtin_agent_id")
    if agent is None:
        r.add("C2", "WARN", "ctrlai_builtin_agent_id not set: Hermes built-in Tools stay blocked without a PRE")
    else:
        r.add("C2", "PASS", f"ctrlai_builtin_agent_id = {agent!r} (must equal the server's ARSF_BUILTIN_AGENT_ID)")
    if s.get("ctrlai_builtin_tools") is not None:
        r.add("C2", "PASS", f"ctrlai_builtin_tools narrows built-ins to {s.get('ctrlai_builtin_tools')!r}")
    rdir = s.get("ctrlai_receipt_dir")
    if rdir is None:
        r.add("C2", "WARN", "ctrlai_receipt_dir not set: no local receipts (ctrlai_receipt.py cannot show a session)")
    else:
        path = Path(os.path.expanduser(str(rdir)))
        r.add("C2", "PASS" if path.is_absolute() else "FAIL", f"ctrlai_receipt_dir = {path}")
    servers = sorted((cfg.get("mcp_servers") or {}).keys())
    r.add("M1", "PASS", f"MCP servers configured: {servers}")
    for name in expect_mcp:
        if name in servers:
            r.add("M1", "PASS", f"MCP server '{name}' present: its calls go out as mcp_server_id '{name}'")
        else:
            r.add("M1", "FAIL", f"no MCP server named '{name}': the Hermes config name must equal the SPS "
                  "source id, or the Contruler finds no profile for its Tools")
    return url


def check_server(r: Report, url: str | None):
    if not url:
        r.add("S1", "FAIL", "no ARSF URL to check")
        return
    for path, want in (("/healthz", None), ("/readyz", "READY")):
        try:
            with urllib.request.urlopen(url.rstrip("/") + path, timeout=5) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
                ok = want is None or body.get("status") == want
                r.add("S1", "PASS" if ok else "FAIL", f"GET {path} -> {resp.status} {body.get('status')}")
        except Exception as exc:
            r.add("S1", "FAIL", f"GET {path} failed ({type(exc).__name__})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--hermes-home", default=os.environ.get("HERMES_HOME") or "~/.hermes")
    ap.add_argument("--hermes-src", help="default: <hermes home>/hermes-agent")
    ap.add_argument("--expect-mcp", nargs="*", default=[])
    ap.add_argument("--check-server", action="store_true")
    ap.add_argument("--json")
    args = ap.parse_args(argv)
    home = Path(os.path.expanduser(args.hermes_home))
    src = Path(os.path.expanduser(args.hermes_src)) if args.hermes_src else home / "hermes-agent"
    r = Report()
    check_home(r, home)
    if check_source(r, src):
        check_patch(r, src)
    check_plugin(r, home)
    cfg, why = load_config(home)
    url = None
    if cfg is None:
        r.add("C1", "FAIL", f"config not checked: {why}")
    else:
        url = check_config(r, cfg, args.expect_mcp)
    if args.check_server:
        check_server(r, url)
    for i in r.items:
        print(f"{i['level']:4} {i['check']} {i['message']}")
    print("RESULT", "FAIL" if r.failed else "PASS")
    if args.json:
        Path(args.json).write_text(json.dumps(r.items, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if r.failed else 0


if __name__ == "__main__":
    sys.exit(main())
