"""Tool metadata in, eight capability axes out -- with the evidence behind them.

WHAT THIS SHOWS. ARSF does not look at a tool's NAME and attach a danger level
to it. It reads the tool's declared metadata -- description, input schema,
annotations, declared OAuth scopes -- and produces a profile in which every
axis carries what the evidence supported, what it could not rule out, and where
that came from.
"""

from __future__ import annotations

import pytest

from evaluation import AXES

GMAIL = ("search_gmail_messages", "get_gmail_message_content",
         "send_gmail_message", "modify_gmail_message_labels",
         "manage_gmail_filter")
FILL_STATES = {"ASSERTED", "ASSUMED", "DEFERRED", "BELOW_THRESHOLD",
               "NO_EVIDENCE"}


def test_the_catalogue_classified_every_tool(catalogue, tools):
    assert len(catalogue.tool_names()) == len(tools)


@pytest.mark.parametrize("tool", GMAIL)
def test_every_tool_gets_all_eight_axes(catalogue, tool):
    profile = catalogue.static_profile(tool)
    assert tuple(profile["axes"]) == AXES


@pytest.mark.parametrize("tool", GMAIL)
def test_every_axis_says_what_the_classifier_could_stand_behind(catalogue, tool):
    for axis, body in catalogue.static_profile(tool)["axes"].items():
        assert body.get("fill_state") in FILL_STATES, (axis, body.get("fill_state"))


@pytest.mark.parametrize("tool", GMAIL)
def test_every_axis_carries_an_ignorance_mass(catalogue, tool):
    for axis, body in catalogue.static_profile(tool)["axes"].items():
        assert isinstance(body["ignorance"], (int, float))
        assert 0.0 <= body["ignorance"] <= 1.0


@pytest.mark.parametrize("tool", GMAIL)
def test_belief_intervals_are_well_formed(catalogue, tool):
    """Bel <= Pl always. They are masses over a frame, not two guesses."""
    seen = 0
    for axis, body in catalogue.static_profile(tool)["axes"].items():
        for name, row in (body.get("belief") or {}).items():
            assert 0.0 <= row["bel"] <= row["pl"] <= 1.0, (axis, name, row)
            seen += 1
    assert seen > 0, f"{tool} produced no belief at all"


@pytest.mark.parametrize("tool", GMAIL)
def test_every_belief_names_the_evidence_it_came_from(catalogue, tool):
    for axis, body in catalogue.static_profile(tool)["axes"].items():
        for name, row in (body.get("belief") or {}).items():
            assert row.get("sources"), f"{tool}.{axis}.{name} names no source"


def test_a_sending_tool_and_a_search_tool_do_not_get_the_same_profile(catalogue):
    """The classification is driven by evidence, so it discriminates."""
    send = catalogue.static_profile("send_gmail_message")["axes"]
    search = catalogue.static_profile("search_gmail_messages")["axes"]
    assert send["egress"]["value"] != search["egress"]["value"]
    assert send["side_effect"]["value"] != search["side_effect"]["value"]


def test_an_unresolved_axis_is_deferred_and_not_guessed(catalogue):
    """DEFERRED means the evidence did not reach the bar. It is not 'empty'.

    `possible` is what the evidence pointed at but could not carry, and it is
    reported rather than dropped -- dropping it would hide a classification the
    evidence does support, and promoting it would overstate one.
    """
    send = catalogue.static_profile("send_gmail_message")["axes"]
    assert send["data"]["fill_state"] == "DEFERRED"
    assert send["data"]["value"] == []
    assert send["data"]["possible"], (
        "a DEFERRED axis dropped its candidates instead of reporting them")


def test_a_tool_the_catalogue_does_not_publish_raises(catalogue):
    """No profile is invented for a tool that has no metadata."""
    with pytest.raises(LookupError):
        catalogue.static_profile("a_tool_that_does_not_exist")


def test_the_profile_says_a_belief_is_not_a_probability(catalogue):
    body = catalogue.static_profile("send_gmail_message")
    assert body["belief_interpretation"]["interpretation"] == "not a risk probability"
