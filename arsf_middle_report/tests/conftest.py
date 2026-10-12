"""One canonical run, shared by every test in this directory.

The run is REAL: the same `collect()` the thirteen scripts call, against a real
public Evaluation Core checkout and the Core's own fixtures. Nothing here stubs
the Core out -- a suite that mocked the thing under test would test the mock.

WHY THIS SUITE IS A SEPARATE DIRECTORY WITH A SEPARATE pytest CONFIG. Two ARSF
trees cannot be bound in one interpreter. The private tree and the public Core
both publish a module called `arsf_paths`, and whichever is imported first wins
for the whole process -- so a run that collected both suites bound the public
`arsf_paths` and then handed it to the legacy collector, which asked it for a
path only the private tree has. The failure was loud by luck; a tree that
happened to answer would have been worse.

So the two suites run apart, and `core_source.put_core_on_path` refuses to bind
a second tree rather than letting the two mix:

    pytest                          the legacy suite, against the PRIVATE tree
    pytest -c pytest_canonical.ini  this suite, against the PUBLIC Core

Where this overlay is DEPLOYED only this suite ships, and it is `tests/` there.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

OVERLAY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(OVERLAY))

from src import artifact_views                                    # noqa: E402
from src.canonical_io import ARTIFACT_FILENAMES, CANONICAL_DIR    # noqa: E402
from src.evaluation_core_collector import collect, load_config    # noqa: E402

SCRIPTS = {n: OVERLAY / name.replace(".json", ".py")
           for n, name in ARTIFACT_FILENAMES.items()}


@pytest.fixture(scope="session")
def config():
    return load_config()


@pytest.fixture(scope="session")
def run(config):
    return collect(config)


@pytest.fixture(scope="session")
def artifacts(run):
    """All thirteen, built from the one run. Keyed by number."""
    return {n: artifact_views.build(n, run) for n in ARTIFACT_FILENAMES}


@pytest.fixture(scope="session")
def written(artifacts, tmp_path_factory):
    """The thirteen JSON files, written to a temp directory.

    A temp directory rather than `output/canonical/` so that running the suite
    never overwrites what a reader is looking at, and so that a failing test
    cannot leave a half-written artifact behind as if it were a measurement.
    """
    from src.canonical_exporter import export_all
    out = tmp_path_factory.mktemp("canonical")
    export_all(artifacts, directory=out)
    return out


def run_script(number: int, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS[number]), *args],
                          cwd=str(OVERLAY), capture_output=True, text=True,
                          timeout=600)


def walk(obj, path=""):
    """Every (path, key, value) in a nested structure, leaves included."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            here = f"{path}.{k}" if path else str(k)
            yield here, k, v
            yield from walk(v, here)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            here = f"{path}[{i}]"
            yield here, None, v
            yield from walk(v, here)


def load(directory: Path, number: int):
    return json.loads((directory / ARTIFACT_FILENAMES[number]).read_text(encoding="utf-8"))
