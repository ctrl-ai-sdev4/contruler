"""One classified catalogue for the whole suite. Classifying 123 tools is the
expensive part; doing it once keeps the suite under a few seconds."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "core"))

from evaluation import Evaluator, load_metadata, load_scenario  # noqa: E402
from evaluation_dev import local_evaluator
from reach.authorization import Boundary                        # noqa: E402

#: C_base for the suite. SUPPLIED, exactly as a deployment would supply one:
#: a read-only agent, allowed to discover and read, and allowed side effects
#: that are reversible or one-time. Nothing derives it.
READ_ONLY = {"action": ["DISCOVER", "READ"],
             "side_effect": ["NONE", "REVERSIBLE", "ONE_TIME"]}


@pytest.fixture(scope="session")
def tools():
    return load_metadata()


@pytest.fixture(scope="session")
def boundary():
    return Boundary(capability=READ_ONLY, note="test C_base, supplied")


@pytest.fixture(scope="session")
def catalogue(tools, boundary):
    """A classified catalogue. Shared; each test calls `.begin()` for a fresh
    trajectory, so no test sees another's runtime state."""
    return local_evaluator(tools, server="google_workspace", boundary=boundary)


@pytest.fixture()
def ev(catalogue):
    catalogue.begin(data_source="SYNTHETIC")
    return catalogue


@pytest.fixture(scope="session")
def scenarios():
    return {name: load_scenario(name) for name in
            ("gmail_normal", "gmail_protected_egress",
             "gmail_protected_egress_direct")}
