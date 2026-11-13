#!/usr/bin/env python3
"""CTRL+AI receipts for one `hermes chat` session (2026-11-12). Standard library only.

    python3 ctrlai_receipt.py list    --hermes-home ~/.hermes
    python3 ctrlai_receipt.py show latest --hermes-home ~/.hermes [--json out.json] [--no-server]
    python3 ctrlai_receipt.py show <hermes session id> --dir <receipt dir> \
        --server-url https://contruler.example --control-token-file <file>

Two sources, one key per call:
  * the Adapter's local receipt lines (`ctrlai_receipt_dir`, one file per Hermes session): Hermes
    session id + tool_call_id -> ARSF evaluation_id, source, control outcome, Handler entries,
    POST status, execution, settlement and ACK;
  * ARSF's per-evaluation receipt (`GET /v1/runtime/evaluations/{evaluation_id}/receipt`, the
    Adapter's control token): SPS profile, S(t) as the D1 carried it, PD decision and matched rules,
    EN directive, recorded settlement.
The session receipt then shows, for each call after the first, which earlier call's row entered
its `state.trajectory` (execution and returned sensitivity) -- what the earlier call LEFT for the
next evaluation.

Reads `<hermes home>/config.yaml` only for `plugins.entries.ctrlai_adapter.settings`
(ctrlai_receipt_dir, ctrlai_arsf_url, ctrlai_control_token); a token is never printed or written.
Server receipts fetched are cached next to the session file (`<session>.server.json`, 0600):
ARSF keeps them in memory only, so read them before the Contruler restarts.
Exit: 0 shown; 2 usage / no such session; 3 server receipts incomplete (local part still shown).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def session_file_name(session_id: str) -> str:
    """Same rule as ctrlai_adapter.receipts.session_file_name (kept in sync by a test)."""
    text = session_id if isinstance(session_id, str) and session_id else "no-session"
    digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:10]
    return f"{_SAFE.sub('_', text)[:80]}-{digest}.jsonl"


# ------------------------------------------------------------------ config
def _load_yaml(path: Path):
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        return yaml.safe_load(text)
    except ImportError:
        pass
    try:
        from ruamel.yaml import YAML  # type: ignore
        return YAML(typ="safe").load(text)
    except ImportError:
        raise SystemExit("config.yaml needs PyYAML or ruamel.yaml: run this with Hermes' own Python, "
                         "or pass --dir / --server-url / --control-token-file")


def adapter_settings(hermes_home: str | None) -> dict:
    if not hermes_home:
        return {}
    path = Path(os.path.expanduser(hermes_home)) / "config.yaml"
    if not path.is_file():
        raise SystemExit(f"no config.yaml in {path.parent}")
    cfg = _load_yaml(path) or {}
    entry = (((cfg.get("plugins") or {}).get("entries") or {}).get("ctrlai_adapter") or {})
    return dict(entry.get("settings") or {})


# ------------------------------------------------------------------ local receipts
def read_lines(path: Path) -> list[dict]:
    out = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    out.append({"unreadable_line": True})
    return out


def sessions(directory: Path) -> list[dict]:
    rows = []
    for path in sorted(directory.glob("*.jsonl")):
        lines = [x for x in read_lines(path) if x.get("kind") == "adapter_call"]
        if not lines:
            continue
        counts: dict[str, int] = {}
        for x in lines:
            counts[str(x.get("execution"))] = counts.get(str(x.get("execution")), 0) + 1
        rows.append({"hermes_session_id": lines[0].get("hermes_session_id"), "file": path.name,
                     "calls": len(lines), "first_utc": lines[0].get("written_utc"),
                     "last_utc": lines[-1].get("written_utc"), "executions": counts,
                     "mtime": path.stat().st_mtime})
    return sorted(rows, key=lambda r: r["mtime"])


# ------------------------------------------------------------------ server receipts
def fetch_receipt(url: str, token: str, evaluation_id: str, timeout: float = 10.0) -> dict:
    target = url.rstrip("/") + "/v1/runtime/evaluations/" + urllib.parse.quote(evaluation_id, safe="") + "/receipt"
    req = urllib.request.Request(target, headers={"Authorization": f"Bearer {token}",
                                                  "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return {"ok": True, "receipt": json.loads(resp.read().decode("utf-8"))}
    except urllib.error.HTTPError as exc:
        code = None
        try:
            code = (json.loads(exc.read().decode("utf-8")).get("error") or {}).get("code")
        except Exception:
            pass
        return {"ok": False, "http": exc.code, "code": code}
    except Exception as exc:
        return {"ok": False, "transport": type(exc).__name__}


# ------------------------------------------------------------------ chain
def carried_row(next_receipt: dict | None, call_index):
    if not next_receipt or call_index is None:
        return None
    rows = ((next_receipt.get("state_before") or {}).get("trajectory")) or []
    return next((r for r in rows if r.get("index") == call_index), None)


def describe_carry(row: dict | None) -> str:
    if row is None:
        return "NOT_OBSERVED (no later evaluation in this session, or no server receipt)"
    execution = row.get("execution")
    sens = row.get("returned_sensitivity")
    if execution == "NOT_EXECUTED":
        return "NOT_EXECUTED history only (no returned value)"
    if execution == "EXECUTION_UNKNOWN":
        return "EXECUTION_UNKNOWN history (no returned value read)"
    if isinstance(sens, list) and sens:
        labels = sorted({f"{s.get('category')}->{s.get('level')}" for s in sens if isinstance(s, dict)})
        return "EXECUTED, returned sensitivity carried: " + ", ".join(labels)
    if isinstance(sens, list):
        return "EXECUTED, result read, no data category recognised ([])"
    return "EXECUTED, no result reading (null)"


def build(lines: list[dict], server: dict[str, dict]) -> dict:
    calls = []
    for x in lines:
        if x.get("kind") != "adapter_call":
            continue
        eid = x.get("evaluation_id")
        srv = server.get(eid) if eid else None
        rec = (srv or {}).get("receipt") if (srv or {}).get("ok") else None
        dec = (rec or {}).get("decision") or {}
        ack = (x.get("settlement") or {}).get("ack") or {}
        calls.append({
            "hermes_session_id": x.get("hermes_session_id"), "call_id": x.get("call_id"),
            "registry_name": x.get("registry_name"), "tool": x.get("tool"),
            "evaluation_id": eid, "request_id": x.get("request_id"),
            "profile": (rec or {}).get("profile"),
            "state_before": (rec or {}).get("state_before"),
            "d1_sha256": (rec or {}).get("d1_sha256"),
            "pd": dec.get("pd"), "en": dec.get("en"),
            "adapter_control": x.get("control"),
            "handler_entries": (x.get("handler") or {}).get("entries"),
            "post_status": (x.get("post") or {}).get("status"),
            "execution": x.get("execution"), "execution_basis": x.get("execution_basis"),
            "callback_state": (x.get("settlement") or {}).get("callback_state"),
            "callback_reason": (x.get("settlement") or {}).get("callback_reason"),
            "ack": {k: ack.get(k) for k in ("call_index", "next_state_index")} if ack else None,
            "server_receipt": "OK" if rec else ("not_requested" if srv is None and eid else
                                                ("no_evaluation" if not eid else srv)),
        })
    chain = []
    for i, call in enumerate(calls):
        call_index = (call["ack"] or {}).get("call_index")
        nxt = next((c for c in calls[i + 1:] if c["state_before"] is not None), None)
        row = carried_row({"state_before": nxt["state_before"]} if nxt else None, call_index)
        chain.append({"from_call": call["call_id"], "from_tool": call["registry_name"],
                      "from_execution": call["execution"], "call_index": call_index,
                      "into_call": nxt["call_id"] if nxt and row else None,
                      "into_field": f"state.trajectory[index={call_index}]" if row else None,
                      "carried": describe_carry(row), "row": row})
    return {"receipt_view_version": "1.0", "calls": calls, "chain": chain}


def markdown(view: dict) -> str:
    out = ["# CTRL+AI session receipt", ""]
    calls = view["calls"]
    if calls:
        out.append(f"Hermes session: `{calls[0]['hermes_session_id']}`  calls: {len(calls)}")
    out += ["", "## Calls", "",
            "| # | tool_call_id | Tool (source) | evaluation | SPS profile | S(t) index | PD (rules) | EN | Handler | execution | ACK |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for n, c in enumerate(calls, 1):
        tool = c["tool"] or {}
        src = tool.get("mcp_server_id") or tool.get("agent_id") or "-"
        pd = c["pd"] or {}
        rules = ",".join(pd.get("matched_rule_ids") or []) or "-"
        en = c["en"] or {}
        adapter = c["adapter_control"] or {}
        st = (c["state_before"] or {}).get("trajectory_index")
        ack = c["ack"] or {}
        out.append(f"| {n} | `{c['call_id']}` | {c['registry_name']} ({tool.get('origin', '-')}:{src}) | "
                   f"`{c['evaluation_id'] or '-'}` | `{((c['profile'] or {}).get('profile_id') or '-')[:16]}` | "
                   f"{st if st is not None else '-'} | {pd.get('decision', '-')} ({rules}) | "
                   f"{en.get('directive') or adapter.get('directive') or adapter.get('outcome') or '-'} | "
                   f"{c['handler_entries']} | {c['execution']} | "
                   f"{c['callback_state']} {ack.get('call_index', '')}->{ack.get('next_state_index', '')} |")
    out += ["", "## What each call left for the next evaluation", ""]
    for link in view["chain"]:
        target = f"-> `{link['into_call']}` {link['into_field']}" if link["into_call"] else ""
        out.append(f"- `{link['from_call']}` {link['from_tool']} ({link['from_execution']}): "
                   f"{link['carried']} {target}")
    out += ["", "Evidence limits: EXECUTED is the Adapter's observation of the Handler call and the ARSF "
            "settlement; it is not proof that the external service completed the work. A held call "
            "(ESCALATE) is not resumed after approval in this version."]
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("list", "show"):
        p = sub.add_parser(name)
        p.add_argument("--hermes-home", help="reads ctrlai_receipt_dir / ctrlai_arsf_url / ctrlai_control_token")
        p.add_argument("--dir", help="receipt directory (overrides the Hermes config)")
        if name == "show":
            p.add_argument("session", help="Hermes session id, or 'latest'")
            p.add_argument("--server-url")
            p.add_argument("--control-token-file")
            p.add_argument("--no-server", action="store_true", help="local receipts only")
            p.add_argument("--json", help="also write the joined receipt as JSON here")
    args = ap.parse_args(argv)
    settings = adapter_settings(args.hermes_home)
    directory = args.dir or settings.get("ctrlai_receipt_dir")
    if not directory:
        print("no receipt directory: set ctrlai_receipt_dir in the Adapter settings or pass --dir", file=sys.stderr)
        return 2
    directory = Path(os.path.expanduser(str(directory)))
    if not directory.is_dir():
        print(f"no receipt directory at {directory} (no settled call yet?)", file=sys.stderr)
        return 2
    rows = sessions(directory)
    if args.cmd == "list":
        for r in rows:
            print(json.dumps({k: v for k, v in r.items() if k != "mtime"}, ensure_ascii=False))
        return 0
    if args.session == "latest":
        if not rows:
            print("no session receipts yet", file=sys.stderr)
            return 2
        session = rows[-1]["hermes_session_id"]
    else:
        session = args.session
    path = directory / session_file_name(session)
    if not path.is_file():
        print(f"no receipts for session {session!r}", file=sys.stderr)
        return 2
    lines = read_lines(path)
    cache_path = path.with_suffix(".server.json")
    server: dict = {}
    if cache_path.is_file():
        try:
            server = json.loads(cache_path.read_text(encoding="utf-8"))
        except ValueError:
            server = {}
    incomplete = False
    if not args.no_server:
        url = args.server_url or settings.get("ctrlai_arsf_url")
        token = None
        if args.control_token_file:
            token = Path(os.path.expanduser(args.control_token_file)).read_text(encoding="utf-8").strip()
        elif isinstance(settings.get("ctrlai_control_token"), str):
            token = settings["ctrlai_control_token"].strip()
        if url and token:
            for x in lines:
                eid = x.get("evaluation_id")
                if eid and not (server.get(eid) or {}).get("ok"):
                    server[eid] = fetch_receipt(url, token, eid)
            fd = os.open(cache_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(server, f, ensure_ascii=False, indent=1)
        else:
            print("server receipts skipped: no ARSF URL or control token (use --hermes-home or the flags)",
                  file=sys.stderr)
        incomplete = any(x.get("evaluation_id") and not (server.get(x["evaluation_id"]) or {}).get("ok")
                         for x in lines)
    view = build(lines, server)
    sys.stdout.write(markdown(view))
    if args.json:
        Path(args.json).write_text(json.dumps(view, ensure_ascii=False, indent=1), encoding="utf-8")
    return 3 if incomplete else 0


if __name__ == "__main__":
    sys.exit(main())
