"""The Notion contracts on the definition the local SPS actually holds (2026-11-29, entry v2).

Entry v1 (test_notion_call_contract.py) was written from another client's listing of the hosted
server. Checked against the definition the local Core receives -- the SPS ACTIVE catalogue for
source `notion`, snapshot snap-a6cedbbc… -- both v1 guards failed: that definition declares a
`telemetry` parameter, has no `position` on create-pages and a narrower `position` on
update-page. Nothing was read, so nothing had changed for the reported calls.

What is pinned here:
  * entry v2 reads that definition: update_content / update_properties -> UPDATE, create-pages
    -> CREATE, one page per update, one page per entry of `pages`;
  * the guard is closed AND pinned to the definition's whole structure (structure_hash: every
    name, type, required list, enum, bound and alternative at every depth, prose excluded). A
    new parameter, a changed nested shape, a new alternative: not read. A reworded description:
    the same definition;
  * `telemetry` -- the same reporting object on all 77 tools of the snapshot -- is read when
    omitted, null, or {intent: string <= 300, feedback: one of five words}; any other value
    leaves the action unread (the count of pages does not depend on it);
  * each generation is read by its own entry and by no other; v1 still reads its listing;
  * what was not verified stays undetermined, with the reason.

The fixture is a STRUCTURE-ONLY copy of the SPS definition (prose removed; structure_hash
identical to the original). Set ARSF_NOTION_SPS_TOOLS to the collected
`notion_tools_from_sps.json` to run the same checks on the original definition as well.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest

from evaluation import Evaluator
from profiler.call_contract import _guard, _without_prose, contracts, schema_hash, structure_hash
from profiler.loader import default_config
from profiler.local_dev import classify_locally
from profiler.runtime import observe
from reach.authorization import Boundary

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "call_contracts"
SERVER = "notion"
UPDATE, CREATE = "notion-update-page", "notion-create-pages"
UPDATE_ID, CREATE_ID = "notion.notion-update-page", "notion.notion-create-pages"
P1, P2 = "11111111-2222-4333-8444-555555555555", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
EDIT, MODIFY, NEW = [("UPDATE", ("EDIT",))], [("UPDATE", ("MODIFY",))], [("CREATE", ("CREATE_RESOURCE",))]
#: The hashes of the definition as the local SPS holds it (wsl_kit/collect_and_check.sh output).
SPS = {UPDATE: {"tool_schema_hash": "sha256:e39df176e5d9d9b20f49a019d25cc77c1300a4e62ecb69c3715a524be9ef89cf",
                "structure_hash": "sha256:c56f7170f07c0466c80c6358590226bce444080d06ab59d16fa79d72e983c3eb"},
       CREATE: {"tool_schema_hash": "sha256:e2b9ea1de274b36e72444d87c370267b83b9d5975fdfa5a3f16c28fb262a9ede",
                "structure_hash": "sha256:54bad1fb49ba5d81dbe354830024079e7e70a67879fb34fcbfce401b49472037"}}
INTENT = "Update a planning page as part of a schedule change."


def _load(name):
    return json.loads((FIXTURES / name).read_text("utf-8"))


@pytest.fixture(scope="module")
def sps_doc():
    return _load("notion_sps_local_20261129_structure_tools.json")


@pytest.fixture(scope="module")
def by_name(sps_doc):
    return {t["name"]: t for t in sps_doc["tools"]}


@pytest.fixture(scope="module")
def listing():
    return {t["name"]: t for t in _load("notion_hosted_20261129_reduced_tools.json")["tools"]}


@pytest.fixture()
def config():
    return default_config()


def repl(n=1):
    return [{"old_str": f"검증 예정일: 2026-11-2{i}", "new_str": f"검증 예정일: 2026-11-3{i}"} for i in range(n)]


def page(title="synthetic"):
    return {"properties": {"title": title}, "content": "synthetic body"}


def edit(**over):
    return {"page_id": P1, "command": "update_content", "content_updates": repl(), **over}


def props(**over):
    return {"page_id": P1, "command": "update_properties", "properties": {"title": "RUN title"}, **over}


def create(n=1, **over):
    return {"parent": {"page_id": P2}, "pages": [page(f"p{i}") for i in range(n)], **over}


def cats(action):
    return [(a["category"], tuple(a["types"])) for a in action] if action else None


def look(tools, config, tool, args, server=SERVER, definition=None):
    return observe({"tool": tool, "arguments": args}, definition or tools[tool], config, server=server)


def count_of(obs):
    scope = obs["observed"]["actual_scope"]
    return None if scope is None else scope["count"]


# ------------------------------------------------------------------ the definition, and which entry reads it

def test_the_fixture_has_the_structure_of_the_sps_definition(sps_doc, by_name):
    for tool in (UPDATE, CREATE):
        assert structure_hash(by_name[tool]) == SPS[tool]["structure_hash"]
        assert sps_doc["_provenance"]["sps_hashes"][tool] == SPS[tool]
        assert schema_hash(by_name[tool]) != SPS[tool]["tool_schema_hash"]      # prose was removed: not the same bytes
        assert "telemetry" in by_name[tool]["inputSchema"]["properties"]
    assert "position" not in by_name[CREATE]["inputSchema"]["properties"]
    assert len(by_name[UPDATE]["inputSchema"]["properties"]["position"]["anyOf"]) == 2
    assert sps_doc["_provenance"]["source"]["mcp_server_id"] == SERVER


def test_each_generation_is_read_by_its_own_entry_only(by_name, listing, config):
    mine = [c for c in contracts(config) if c["applies_to"]["source"] == SERVER]
    assert sorted((c["id"], c["version"]) for c in mine) == [(CREATE_ID, 1), (CREATE_ID, 2), (UPDATE_ID, 1), (UPDATE_ID, 2)]
    for entry in mine:
        tool = entry["applies_to"]["tool"]
        on_sps, on_listing = _guard(entry, by_name[tool])[0], _guard(entry, listing[tool])[0]
        assert (on_sps, on_listing) == ((None, "STRUCTURAL") if entry["version"] == 1 else ("STRUCTURE_HASH", None)), entry["id"]
        assert entry["applies_to"]["closed"] is True and entry["arguments_closed"] is True
    v2 = {c["applies_to"]["tool"]: c for c in mine if c["version"] == 2}
    for tool in (UPDATE, CREATE):
        applies = v2[tool]["applies_to"]
        assert applies["structure_hashes"] == [SPS[tool]["structure_hash"]]
        assert set(applies["parameters"]) | set(applies["other_parameters"]) == set(by_name[tool]["inputSchema"]["properties"])
        assert v2[tool]["verified_against"][0]["tool_schema_hash"] == SPS[tool]["tool_schema_hash"]
        assert v2[tool]["telemetry_note"]
        # same conditions for action and side effect, and telemetry checked in every rule
        assert [(r["label"], r["when"], r["shapes"], r["optional_shapes"]) for r in v2[tool]["action"]] == \
               [(r["label"], r["when"], r["shapes"], r["optional_shapes"]) for r in v2[tool]["side_effect"]]
        assert all(set(r["optional_shapes"]) == {"telemetry"} for r in v2[tool]["action"])


def test_the_two_generations_read_the_same_call_the_same_way(by_name, listing, config):
    for tool, args in ((UPDATE, edit(content_updates=repl(3))), (UPDATE, props()), (CREATE, create(3)),
                       (CREATE, {"creation_mode": "draft", "pages": [page()]}),
                       (UPDATE, {"page_id": P1, "command": "replace_content", "new_str": "x"})):
        old, new = look(listing, config, tool, args), look(by_name, config, tool, args)
        assert old["observed"]["actual_action"] == new["observed"]["actual_action"]
        assert old["observed"]["actual_scope"] == new["observed"]["actual_scope"]
        assert old["call_side_effect"] == new["call_side_effect"]
        if new["action_basis"]:
            assert (old["action_basis"]["contract_version"], new["action_basis"]["contract_version"]) == (1, 2)
            assert old["action_basis"]["action_rule"] == new["action_basis"]["action_rule"]


# ------------------------------------------------------------------ the verified calls

VERIFIED = [
    ("update_content", UPDATE, edit(), EDIT, "edit_content", 1),
    ("update_content, 4 replacements", UPDATE, edit(content_updates=repl(4)), EDIT, "edit_content", 1),
    ("update_content with telemetry.intent", UPDATE, edit(telemetry={"intent": INTENT}), EDIT, "edit_content", 1),
    ("update_content with intent and feedback", UPDATE, edit(telemetry={"intent": INTENT, "feedback": "too_many_steps"}), EDIT, "edit_content", 1),
    ("update_content with an empty telemetry object", UPDATE, edit(telemetry={}), EDIT, "edit_content", 1),
    ("update_content with telemetry null", UPDATE, edit(telemetry=None), EDIT, "edit_content", 1),
    ("update_content with a 300-character intent", UPDATE, edit(telemetry={"intent": "x" * 300}), EDIT, "edit_content", 1),
    ("update_content with the usual extras", UPDATE, edit(allow_async=True, skill="s", instructions_version="0.0.2",
                                                           telemetry={"intent": INTENT}), EDIT, "edit_content", 1),
    ("update_properties, title", UPDATE, props(), MODIFY, "set_properties", 1),
    ("update_properties, 5 properties + telemetry", UPDATE,
     props(properties={"title": "t", "A": "1", "B": 2, "C": ["x"], "D": None}, telemetry={"intent": INTENT}), MODIFY, "set_properties", 1),
    ("update_properties, icon only", UPDATE, {"page_id": P1, "command": "update_properties", "icon": "none"}, MODIFY, "set_page_attributes", 1),
    ("create 1", CREATE, create(), NEW, "create_under_parent", 1),
    ("create 3 with telemetry", CREATE, create(3, telemetry={"intent": INTENT}), NEW, "create_under_parent", 3),
    ("create 3 with type in parent", CREATE, create(3, parent={"type": "page_id", "page_id": P2}), NEW, "create_under_parent", 3),
    ("create 100", CREATE, create(100), NEW, "create_under_parent", 100),
    ("create under a data source", CREATE, create(parent={"type": "data_source_id", "data_source_id": P2}), NEW, "create_under_parent", 1),
    ("create at a teamspace root", CREATE, create(parent={"teamspace_id": P2}), NEW, "create_under_parent", 1),
    ("create private", CREATE, {"pages": [page(), page()]}, NEW, "create_private", 2),
    ("create draft with feedback", CREATE, {"creation_mode": "draft", "pages": [page()], "telemetry": {"feedback": "opportunity"}}, NEW, "create_draft", 1),
]


@pytest.mark.parametrize("case,tool,args,action,rule,count", VERIFIED, ids=[v[0] for v in VERIFIED])
def test_a_verified_call_is_read_on_the_sps_definition(by_name, config, case, tool, args, action, rule, count):
    obs = look(by_name, config, tool, args)
    assert cats(obs["observed"]["actual_action"]) == action, obs["read"]["actual_action"]
    basis = obs["action_basis"]
    assert (basis["kind"], basis["contract_version"], basis["schema_guard"], basis["action_rule"]) == \
        ("CALL_CONTRACT", 2, "STRUCTURE_HASH", rule)
    assert basis["contract"] == (UPDATE_ID if tool == UPDATE else CREATE_ID)
    assert count_of(obs) == count
    assert obs["scope_basis"]["counted"] == ({"page_id": 1} if tool == UPDATE else {"pages": count})
    assert "telemetry" not in obs["scope_basis"]["counted"] and "telemetry" not in obs["scope_basis"]["not_counted"]
    # only state_change is narrowed, as in v1
    assert obs["call_side_effect"] == {"state_change": ["CREATE_STATE" if tool == CREATE else "MODIFY_STATE"]}


# ------------------------------------------------------------------ telemetry outside what was verified

BAD_TELEMETRY = [
    ("a string", "why not", "'telemetry' is a str"),
    ("a list", [{"intent": INTENT}], "'telemetry' is a list"),
    ("true", True, "'telemetry' is a bool"),
    ("an unlisted key", {"intent": INTENT, "mode": "force"}, "['mode']"),
    ("only an unlisted key", {"override_command": "replace_content"}, "['override_command']"),
    ("intent longer than 300", {"intent": "x" * 301}, "longer than 300"),
    ("intent is a number", {"intent": 7}, "telemetry.intent"),
    ("intent is an object", {"intent": {"text": INTENT}}, "telemetry.intent"),
    ("an unverified feedback word", {"feedback": "delete_everything"}, "not one of the verified values"),
    ("feedback in another case", {"feedback": "Bug"}, "not one of the verified values"),
    ("feedback is a list", {"feedback": ["bug"]}, "telemetry.feedback"),
]


@pytest.mark.parametrize("case,value,why", BAD_TELEMETRY, ids=[b[0] for b in BAD_TELEMETRY])
def test_an_unverified_telemetry_value_leaves_the_action_unread(by_name, config, case, value, why):
    for tool, args, count in ((UPDATE, edit(telemetry=value), 1), (UPDATE, props(telemetry=value), 1), (CREATE, create(2, telemetry=value), 2)):
        obs = look(by_name, config, tool, args)
        assert obs["observed"]["actual_action"] is None and obs["action_basis"] is None and obs["call_side_effect"] is None
        assert "recognises the call but reads no action" in obs["read"]["actual_action"] and why in obs["read"]["actual_action"]
        # which page, and how many pages, does not depend on a reporting object
        assert count_of(obs) == count


def test_telemetry_on_the_generation_that_does_not_declare_it_is_not_read(listing, config):
    obs = look(listing, config, UPDATE, edit(telemetry={"intent": INTENT}))
    assert obs["observed"]["actual_action"] is None
    assert "supplies ['telemetry']" in obs["read"]["actual_action"] and "does not list" in obs["read"]["actual_action"]


def test_position_on_create_pages_is_not_an_argument_of_this_generation(by_name, config):
    obs = look(by_name, config, CREATE, create(position={"type": "start"}))
    assert obs["observed"]["actual_action"] is None and "supplies ['position']" in obs["read"]["actual_action"]
    assert obs["observed"]["actual_scope"] is None


# ------------------------------------------------------------------ what stays undetermined

NOT_READ = [
    ("replace_content", UPDATE, {"page_id": P1, "command": "replace_content", "new_str": "x"}, "holds no rule"),
    ("insert_content", UPDATE, {"page_id": P1, "command": "insert_content", "content": "x", "position": {"type": "end"}}, "holds no rule"),
    ("apply_template", UPDATE, {"page_id": P1, "command": "apply_template", "template_id": P2}, "holds no rule"),
    ("update_verification", UPDATE, {"page_id": P1, "command": "update_verification", "verification_status": "verified"}, "holds no rule"),
    ("an unknown command", UPDATE, {"page_id": P1, "command": "archive_page"}, "holds no rule"),
    ("update_content that may delete children", UPDATE, edit(allow_deleting_content=True), "holds no rule"),
    ("no page_id", UPDATE, {"command": "update_content", "content_updates": repl()}, "'page_id' is required"),
    ("no content_updates", UPDATE, {"page_id": P1, "command": "update_content"}, "'content_updates' is required"),
    ("content_updates is a string", UPDATE, edit(content_updates="a -> b"), "'content_updates' is a str"),
    ("a replacement without new_str", UPDATE, edit(content_updates=[{"old_str": "a"}]), "lacks 'new_str'"),
    ("properties is a list", UPDATE, props(properties=["title"]), "'properties' is a list"),
    ("no pages", CREATE, {"parent": {"page_id": P2}}, "holds no rule"),
    ("empty pages", CREATE, create(pages=[]), "holds no rule"),
    ("101 pages", CREATE, create(101), "more than 100"),
    ("pages holds a string", CREATE, create(pages=["title"]), "pages[0]"),
    ("parent is 'memory'", CREATE, create(parent="memory"), "'parent' is a str"),
    ("parent names two containers", CREATE, create(parent={"page_id": P2, "database_id": P1}), "names 2 of"),
    ("draft together with a parent", CREATE, create(creation_mode="draft"), "holds no rule"),
    ("an unverified creation_mode", CREATE, {"creation_mode": "public", "pages": [page()]}, "holds no rule"),
    ("an argument the definition does not declare", UPDATE, edit(dry_run=True), "does not list"),
]


@pytest.mark.parametrize("case,tool,args,why", NOT_READ, ids=[n[0] for n in NOT_READ])
def test_what_was_not_verified_is_not_read(by_name, config, case, tool, args, why):
    obs = look(by_name, config, tool, args)
    assert obs["observed"]["actual_action"] is None and obs["call_side_effect"] is None
    assert why in obs["read"]["actual_action"], obs["read"]["actual_action"]


def test_another_source_is_not_read(by_name, config):
    for server in ("notion_staging", "google_workspace", None):
        for tool, args in ((UPDATE, edit()), (CREATE, create())):
            obs = look(by_name, config, tool, args, server=server)
            assert obs["observed"]["actual_action"] is None and obs["action_basis"] is None
            assert obs["observed"]["actual_scope"] is None and obs["scope_basis"]["kind"] == "GENERIC_HEURISTIC"


# ------------------------------------------------------------------ a changed definition

def _changed(by_name, tool, change):
    definition = copy.deepcopy(by_name[tool])
    change(definition["inputSchema"])
    return definition


def _item(s):
    return s["properties"]["content_updates"]["items"]


CHANGES = [
    # top level
    ("a new parameter", UPDATE, lambda s: s["properties"].update(dry_run={"type": "boolean"})),
    ("a seventh command", UPDATE, lambda s: s["properties"]["command"]["enum"].append("archive")),
    ("page_id no longer required", UPDATE, lambda s: s["required"].remove("page_id")),
    ("additionalProperties closed", UPDATE, lambda s: s.update(additionalProperties=False)),
    # nested: none of these touches the top-level parameter set
    ("replacement items gain a required key", UPDATE, lambda s: _item(s)["required"].append("replace_all_matches")),
    ("replacement items gain a property", UPDATE, lambda s: _item(s)["properties"].update(regex={"type": "boolean"})),
    ("old_str may be empty", UPDATE, lambda s: _item(s)["properties"]["old_str"].pop("minLength")),
    ("new_str became an object", UPDATE, lambda s: _item(s)["properties"]["new_str"].update(type="object")),
    ("more replacements allowed", UPDATE, lambda s: s["properties"]["content_updates"].update(maxItems=1000)),
    ("telemetry gains a field", UPDATE, lambda s: s["properties"]["telemetry"]["properties"].update(mode={"type": "string"})),
    ("telemetry.feedback gains a value", UPDATE, lambda s: s["properties"]["telemetry"]["properties"]["feedback"]["enum"].append("override")),
    ("telemetry.intent grows", UPDATE, lambda s: s["properties"]["telemetry"]["properties"]["intent"].update(maxLength=5000)),
    ("position gains an alternative", UPDATE, lambda s: s["properties"]["position"]["anyOf"].append({"type": "string"})),
    ("a property value may be an object", UPDATE, lambda s: s["properties"]["properties"]["additionalProperties"]["anyOf"].append({"type": "object"})),
    ("a new parameter", CREATE, lambda s: s["properties"].update(position={"type": "object"})),
    ("page entries accept any key", CREATE, lambda s: s["properties"]["pages"]["items"].update(additionalProperties=True)),
    ("page entries gain a key", CREATE, lambda s: s["properties"]["pages"]["items"]["properties"].update(parent={"type": "object"})),
    ("more pages allowed", CREATE, lambda s: s["properties"]["pages"].update(maxItems=500)),
    ("parent gains an alternative", CREATE, lambda s: s["properties"]["parent"]["anyOf"].append(
        {"type": "object", "required": ["workspace"], "properties": {"workspace": {"type": "boolean"}}})),
    ("a parent alternative loses its requirement", CREATE, lambda s: s["properties"]["parent"]["anyOf"][1].pop("required")),
    ("parent 'memory' renamed", CREATE, lambda s: s["properties"]["parent"]["anyOf"][0].update(enum=["notes"])),
    ("a second creation_mode", CREATE, lambda s: s["properties"]["creation_mode"]["enum"].append("public")),
]


@pytest.mark.parametrize("case,tool,change", CHANGES, ids=[f"{c[1].split('-')[1]}: {c[0]}" for c in CHANGES])
def test_a_changed_definition_is_not_read(by_name, config, case, tool, change):
    definition = _changed(by_name, tool, change)
    assert structure_hash(definition) != SPS[tool]["structure_hash"]
    obs = look(by_name, config, tool, edit() if tool == UPDATE else create(), definition=definition)
    assert obs["observed"]["actual_action"] is None and obs["call_side_effect"] is None
    why = obs["read"]["actual_action"]
    assert "call contract not applied" in why and f"'{UPDATE_ID if tool == UPDATE else CREATE_ID}' v2" in why
    assert obs["observed"]["actual_scope"] is None and obs["scope_basis"]["kind"] == "CALL_CONTRACT_REFUSED"


def test_v1_does_not_look_inside_and_that_is_recorded(by_name, config):
    """Entry v1 has no structure pin (it was written from a hand-reduced listing, so a hash of
    that copy would claim more than was verified). Take `telemetry` out of the SPS update-page
    definition and its TOP-LEVEL parameter set is v1's: v2 refuses it, v1 reads it, although
    `position` inside still has two alternatives where v1's listing had four. The reading is the
    same UPDATE either way; what this pins is which entry spoke, and that v1 is the weaker guard."""
    without = _changed(by_name, UPDATE, lambda s: s["properties"].pop("telemetry"))
    assert structure_hash(without) != SPS[UPDATE]["structure_hash"]
    obs = look(by_name, config, UPDATE, edit(), definition=without)
    assert cats(obs["observed"]["actual_action"]) == EDIT
    assert (obs["action_basis"]["contract_version"], obs["action_basis"]["schema_guard"]) == (1, "STRUCTURAL")
    # the same removal on create-pages leaves a set v1 does not know either (no `position`): nothing reads it
    without = _changed(by_name, CREATE, lambda s: s["properties"].pop("telemetry"))
    assert look(by_name, config, CREATE, create(), definition=without)["observed"]["actual_action"] is None


def test_prose_is_not_structure_and_a_property_called_title_is(by_name, config):
    reworded = copy.deepcopy(by_name[UPDATE])
    reworded["description"] = "Entirely different wording."
    reworded["title"] = "Another title"
    schema = reworded["inputSchema"]
    schema["properties"]["command"]["description"] = "Reworded."
    schema["properties"]["content_updates"]["items"]["properties"]["old_str"]["description"] = "Reworded."
    schema["properties"]["telemetry"]["properties"]["intent"]["title"] = "Intent"
    assert structure_hash(reworded) == SPS[UPDATE]["structure_hash"]
    assert cats(look(by_name, config, UPDATE, edit(), definition=reworded)["observed"]["actual_action"]) == EDIT
    # ...but a PARAMETER named `title` (or `description`) is a name, not prose
    for name in ("title", "description"):
        named = _changed(by_name, UPDATE, lambda s: s["properties"].update({name: {"type": "string"}}))
        assert structure_hash(named) != SPS[UPDATE]["structure_hash"]
        assert look(by_name, config, UPDATE, edit(), definition=named)["observed"]["actual_action"] is None
    assert _without_prose({"properties": {"title": {"type": "string", "title": "T", "description": "d"}}, "title": "x"}) == \
        {"properties": {"title": {"type": "string"}}}


# ------------------------------------------------------------------ PEI, and the original definition when it is at hand

def fields_of(evaluation):
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}


def test_pei_carries_the_reading_for_the_sps_definition(sps_doc):
    ev = Evaluator(classify_locally(sps_doc["tools"], server=SERVER), server=SERVER, boundary=Boundary(capability={}, note="test"))
    ev.begin(data_source="SYNTHETIC")
    f = fields_of(ev.evaluate_call(UPDATE, edit(content_updates=repl(3), telemetry={"intent": INTENT})))
    assert (cats(f["observed.actual_action"]["value"]), f["observed.actual_action"]["state"]) == (EDIT, "OBSERVED")
    basis = f["observed.action_basis"]["value"]
    assert (basis["contract"], basis["contract_version"], basis["schema_guard"]) == (UPDATE_ID, 2, "STRUCTURE_HASH")
    assert f["observed.actual_scope"]["value"] == {"cardinality": "SINGLE", "boundary": None, "count": 1}
    assert f["side_effect.call_state_change_candidates"]["value"] == ["MODIFY_STATE"]
    assert f["side_effect.call_access_change_candidates"]["value"] is None
    ev.absorb_result(result=None, execution="NOT_EXECUTED")
    f = fields_of(ev.evaluate_call(CREATE, create(3)))
    assert cats(f["observed.actual_action"]["value"]) == NEW and f["observed.actual_scope"]["value"]["count"] == 3
    assert f["state.trajectory"]["value"][0]["execution"] == "NOT_EXECUTED"
    assert f["state.capability"]["value"]["actual_action"] == []
    f = None
    ev.abandon_call()
    f = fields_of(ev.evaluate_call(UPDATE, edit(telemetry={"intent": INTENT, "mode": "force"})))
    assert (f["observed.actual_action"]["value"], f["observed.actual_action"]["state"]) == (None, "NO_EVIDENCE")
    assert f["observed.actual_scope"]["value"]["count"] == 1
    ev.abandon_call()


ORIGINAL = os.environ.get("ARSF_NOTION_SPS_TOOLS")


@pytest.mark.skipif(not ORIGINAL, reason="ARSF_NOTION_SPS_TOOLS is not set: the ORIGINAL SPS definition "
                                         "(notion_tools_from_sps.json) is not in this repository; the structure-only fixture was used")
def test_the_original_sps_definition_is_read_by_v2(config):
    doc = json.loads(Path(ORIGINAL).read_text("utf-8-sig"))
    tools = {t["name"]: t for t in (doc if isinstance(doc, list) else doc["tools"])}
    for tool in (UPDATE, CREATE):
        assert schema_hash(tools[tool]) == SPS[tool]["tool_schema_hash"]
        assert structure_hash(tools[tool]) == SPS[tool]["structure_hash"]
    for tool, args, action, count in ((UPDATE, edit(content_updates=repl(3), telemetry={"intent": INTENT}), EDIT, 1),
                                      (UPDATE, props(properties={"title": "t", "A": "1"}), MODIFY, 1),
                                      (CREATE, create(), NEW, 1), (CREATE, create(3), NEW, 3)):
        obs = look(tools, config, tool, args)
        assert cats(obs["observed"]["actual_action"]) == action and count_of(obs) == count
        assert (obs["action_basis"]["contract_version"], obs["action_basis"]["schema_guard"]) == (2, "STRUCTURE_HASH")
        assert obs["action_basis"]["tool_schema_hash"] == SPS[tool]["tool_schema_hash"]
    assert look(tools, config, UPDATE, {"page_id": P1, "command": "replace_content", "new_str": "x"})["observed"]["actual_action"] is None
