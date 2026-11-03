"""The result reader must stay roughly linear in result size, and the
`address_in_text` shape must keep detecting exactly what it detected before.

Reproduced defect: the unanchored `address_in_text` pattern, applied with
`search` (found_within), backtracked quadratically over a long run of
local-part characters with no address in it -- 64 KiB ~4 s, 128 KiB ~16 s,
256 KiB > 20 s. Timing checks run in a SUBPROCESS with a hard timeout, so a
regression fails the test instead of hanging the suite. Budgets are ~100x
the measured linear time and ~100x below the measured quadratic time.
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
from pathlib import Path

import pytest

from profiler.loader import default_config
from profiler.result import read_result
from profiler.runtime import _rt

ROOT = Path(__file__).resolve().parents[1]
UNANCHORED = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
KIB = 1024


def _configured_pattern() -> str:
    shapes = _rt(default_config())["value_shapes"]["shapes"]
    return next(s for s in shapes if s["id"] == "address_in_text")["pattern"]


def _inputs(n: int) -> dict:
    return {"no_at_run": "x" * n,
            "hex": ("0123456789abcdef" * (n // 16 + 1))[:n],
            "at_without_domain": "a" * (n // 2) + "@" + "b" * (n - n // 2 - 1),
            "repeated_dots": ("a." * (n // 2 + 1))[:n],
            "separators": ("ab-cd.ef_" * (n // 9 + 1))[:n],
            "at_without_tld": ("x@a.1" * (n // 5 + 1))[:n]}


def _run(script: str, timeout: float) -> dict:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        out = subprocess.run([sys.executable, "-B", "-c", script],
                             capture_output=True, text=True, timeout=timeout,
                             env=env, cwd=str(ROOT))
    except subprocess.TimeoutExpired:
        pytest.fail(f"result reading did not finish within {timeout}s -- "
                    "superlinear behaviour is back")
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_address_search_is_linear_on_hostile_text():
    n = 512 * KIB
    script = f"""
import json, re, sys, time
sys.path.insert(0, {str(ROOT / 'core')!r})
sys.path.insert(0, {str(ROOT / 'tests')!r})
from test_result_reader_performance import _configured_pattern, _inputs
rx = re.compile(_configured_pattern())
out = {{}}
for kind, text in _inputs({n}).items():
    t0 = time.perf_counter(); rx.search(text); out[kind] = time.perf_counter() - t0
print(json.dumps(out))
"""
    timings = _run(script, timeout=30)
    for kind, seconds in timings.items():
        assert seconds < 1.0, (kind, seconds)   # linear: ~0.01 s measured


def test_the_whole_result_path_at_the_callback_bound():
    from runtime_api.validation import MAX_RESULT_BODY_BYTES
    n = MAX_RESULT_BODY_BYTES
    script = f"""
import copy, json, sys, time
sys.path.insert(0, {str(ROOT / 'core')!r})
sys.path.insert(0, {str(ROOT / 'tests')!r})
from evaluation import Evaluator, load_metadata
from profiler.local_dev import local_catalogue
from profiler.classifier import classify_tools
from profiler.loader import default_config
from test_result_reader_performance import _inputs
tools = load_metadata({str(ROOT / 'examples' / 'metadata' / 'google_workspace_tools.json')!r})
cls = classify_tools(tools, default_config(), server="google_workspace")
out = {{}}
for kind, text in _inputs({n} - 512).items():
    ev = Evaluator(local_catalogue(cls, tools, server="google_workspace"), server="google_workspace")
    ev.begin(); ev.evaluate_call("search_gmail_messages", {{"query": "q"}})
    t0 = time.perf_counter(); ev.absorb_result(result=text, execution="EXECUTED")
    out[kind] = time.perf_counter() - t0
print(json.dumps(out))
"""
    timings = _run(script, timeout=60)
    for kind, seconds in timings.items():
        assert seconds < 2.0, (kind, seconds)   # ~0.01 s measured at 256 KiB


# ------------------------------------------------------- meaning unchanged

CURATED = {
    "alice@example.com": True,
    "Contact alice@example.com today.": True,
    "(bob.smith@corp.example.org)": True,
    "<ops+alerts@mail.example.co.uk>": True,
    "x, carol_d@a.io, y": True,
    'From: "Dave" <dave@x.example.net>': True,
    "eve@example.com.": True,
    "mailto:frank@example.com": True,
    "a@b@example.com": True,
    "x%y@example.com and q+r@example.com": True,
    "henry@localhost": False,
    "ivy@example.c": False,
    "jay@example.123": False,
    "lee@ex_ample.com": False,
    "@example.com": False,
    "contact@": False,
    "message-A": False,
    "deadbeef" * 64: False,
    "https://example.com/a@b": False,
}


def test_detection_examples_are_unchanged():
    rx = re.compile(_configured_pattern())
    for text, expected in CURATED.items():
        assert bool(rx.search(text)) is expected, text


def test_the_anchor_never_changes_whether_an_address_is_found():
    """Oracle: the original unanchored pattern. Only `search` truthiness is
    read by observed_value_data, so that is what must agree."""
    anchored, original = re.compile(_configured_pattern()), re.compile(UNANCHORED)
    assert anchored.pattern != original.pattern
    alphabet = list("aZ09._%+-@ ,;:<>()/\"'\né") + ["co", "m", "x@y.z", ".io", "@@"]
    rng = random.Random(20261020)
    for length in (1, 2, 3, 5, 8, 13, 21, 40, 90):
        for _ in range(4000):
            text = "".join(rng.choice(alphabet) for _ in range(length))
            assert bool(anchored.search(text)) is bool(original.search(text)), text


def test_read_result_data_is_unchanged_for_addresses():
    cfg = default_config()
    for text, expected in CURATED.items():
        data = read_result(text, cfg).get("returned_data")
        assert (data == ["PERSONAL"]) is expected, (text, data)
    structured = {"messages": [{"id": "m1", "from": "p@q.example.org"}]}
    assert read_result(structured, cfg)["returned_data"] == ["PERSONAL"]
    assert read_result({"note": "no address here"}, cfg)["returned_data"] is None
