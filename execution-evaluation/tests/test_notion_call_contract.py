"""Call contracts for the hosted Notion server: update-page and create-pages (2026-11-29).

Reported (RQ-42, RQ-43): `notion-update-page(command="update_content")` and
`notion-create-pages(parent, pages)` reached Policy Decision with `observed.actual_action`
NO_EVIDENCE -- the selector value is the server's own word, and create-pages has no selector --
so a policy that FORBIDS update / create answered INDETERMINATE (ESCALATE) instead of DENY.

What is pinned:
  * the verified calls are read: update_content -> UPDATE/EDIT, update_properties ->
    UPDATE/MODIFY, create-pages -> CREATE/CREATE_RESOURCE, each with the contract as its basis;
  * the reading is bound to (source `notion`, the exact tool, a definition with exactly the
    verified parameter set whose `command` enumerates exactly the verified values, the
    verified argument structure). Another source,
    another tool with the same command word, a changed definition, an unlisted argument, a
    command outside the verified two, a malformed or out-of-range structure: nothing is read,
    and the reason says WHICH of these it was;
  * `update_content` is NOT a global alias, and the generic selector reading is untouched;
  * the count is pages: one for update-page however many replacements or properties, one per
    entry of `pages` for create-pages, never the parent; it is the REQUEST, not the outcome;
  * only `state_change` is narrowed; the static profile's other candidates stay;
  * PEI carries it, and an unexecuted call teaches the state nothing.

The definitions are a REDUCED copy of the hosted server's listing of 2026-11-29 (see the
fixture's `_provenance`): structure as listed, prose shortened. They are not the deployment's
own tools/list. Page ids are synthetic.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from evaluation import Evaluator
from profiler.call_contract import _guard, contracts, read_call, read_scope
from profiler.loader import default_config
from profiler.local_dev import classify_locally
from profiler.runtime import observe
from reach.authorization import Boundary

ROOT = Path(__file__).resolve().parents[1]
SERVER = "notion"
UPDATE, CREATE = "notion-update-page", "notion-create-pages"
UPDATE_ID, CREATE_ID = "notion.notion-update-page", "notion.notion-create-pages"
P1, P2 = "11111111-2222-4333-8444-555555555555", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
EDIT, MODIFY, NEW = [("UPDATE", ("EDIT",))], [("UPDATE", ("MODIFY",))], [("CREATE", ("CREATE_RESOURCE",))]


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


@pytest.fixture(scope="module")
def tools():
    doc = json.loads((ROOT / "tests" / "fixtures" / "call_contracts"
                      / "notion_hosted_20261129_reduced_tools.json").read_text("utf-8"))
    return doc["tools"]


@pytest.fixture(scope="module")
def by_name(tools):
    return {t["name"]: t for t in tools}


@pytest.fixture()
def config():
    return default_config()


def cats(action):
    return [(a["category"], tuple(a["types"])) for a in action] if action else None


def look(by_name, config, tool, args, server=SERVER, definition=None):
    return observe({"tool": tool, "arguments": args}, definition or by_name[tool], config, server=server)


def count_of(obs):
    scope = obs["observed"]["actual_scope"]
    return None if scope is None else scope["count"]


# ------------------------------------------------------------------ the verified calls

VERIFIED = [
    ("update_content", UPDATE, edit(), EDIT, "edit_content"),
    ("update_content, 3 replacements", UPDATE, edit(content_updates=repl(3)), EDIT, "edit_content"),
    ("update_content, replace_all_matches", UPDATE, edit(content_updates=[{**repl()[0], "replace_all_matches": True}]), EDIT, "edit_content"),
    ("update_content, 100 replacements", UPDATE, edit(content_updates=[{"old_str": f"a{i}", "new_str": ""} for i in range(100)]), EDIT, "edit_content"),
    ("update_content, page URL as id", UPDATE, edit(page_id="https://www.notion.so/" + P1.replace("-", "")), EDIT, "edit_content"),
    ("update_content with tracking / async arguments", UPDATE, edit(allow_async=True, skill="x", instructions_version="0.0.2"), EDIT, "edit_content"),
    ("update_content with nulls for the other commands", UPDATE,
     edit(new_str=None, content=None, properties=None, allow_deleting_content=False, template_id=None), EDIT, "edit_content"),
    ("update_content with an icon", UPDATE, edit(icon="🚀"), EDIT, "edit_content"),
    ("update_properties, title", UPDATE, props(), MODIFY, "set_properties"),
    ("update_properties, several", UPDATE, props(properties={"title": "t", "Status": "Done", "Score": 3, "Tags": ["a"], "Old": None}), MODIFY, "set_properties"),
    ("update_properties, icon only", UPDATE, {"page_id": P1, "command": "update_properties", "icon": "none"}, MODIFY, "set_page_attributes"),
    ("update_properties, full_width false only", UPDATE, {"page_id": P1, "command": "update_properties", "full_width": False}, MODIFY, "set_page_attributes"),
    ("create 1 under a page", CREATE, create(), NEW, "create_under_parent"),
    ("create 3 under a page (with type)", CREATE, create(3, parent={"type": "page_id", "page_id": P2}), NEW, "create_under_parent"),
    ("create 100 under a page", CREATE, create(100), NEW, "create_under_parent"),
    ("create under a database", CREATE, create(parent={"type": "database_id", "database_id": P2}), NEW, "create_under_parent"),
    ("create under a data source", CREATE, create(parent={"data_source_id": P2}), NEW, "create_under_parent"),
    ("create at a teamspace root", CREATE, create(parent={"teamspace_id": P2}), NEW, "create_under_parent"),
    ("create under a page at a position", CREATE, create(position={"type": "start"}), NEW, "create_under_parent"),
    ("create private (no parent)", CREATE, {"pages": [page()]}, NEW, "create_private"),
    ("create draft", CREATE, {"creation_mode": "draft", "pages": [page(), page()]}, NEW, "create_draft"),
    ("create an empty page object", CREATE, create(pages=[{}]), NEW, "create_under_parent"),
    ("create from a template", CREATE, create(pages=[{"properties": {"title": "t"}, "template_id": P1}]), NEW, "create_under_parent"),
]


@pytest.mark.parametrize("case,tool,args,action,rule", VERIFIED, ids=[v[0] for v in VERIFIED])
def test_a_verified_call_is_read(by_name, config, case, tool, args, action, rule):
    obs = look(by_name, config, tool, args)
    assert cats(obs["observed"]["actual_action"]) == action, obs["read"]["actual_action"]
    basis = obs["action_basis"]
    assert basis["kind"] == "CALL_CONTRACT" and basis["action_rule"] == rule
    assert basis["contract"] == (UPDATE_ID if tool == UPDATE else CREATE_ID) and basis["contract_version"] == 1
    assert basis["schema_guard"] == "STRUCTURAL"
    assert obs["read"]["actual_action"].startswith(f"call contract {basis['contract']} rule {rule}")
    # only the dimension the rule names is narrowed
    assert obs["call_side_effect"] == {"state_change": ["CREATE_STATE" if tool == CREATE else "MODIFY_STATE"]}
    assert obs["call_side_effect_basis"]["side_effect_rule"] == rule


# ------------------------------------------------------------------ how many

@pytest.mark.parametrize("tool,args,count,cardinality,counted", [
    (UPDATE, edit(), 1, "SINGLE", {"page_id": 1}),
    (UPDATE, edit(content_updates=repl(7)), 1, "SINGLE", {"page_id": 1}),                  # replacements are not pages
    (UPDATE, props(properties={"a": "1", "b": "2", "c": "3", "d": "4"}), 1, "SINGLE", {"page_id": 1}),   # nor are properties
    (UPDATE, {"page_id": P1, "command": "replace_content", "new_str": "x"}, 1, "SINGLE", {"page_id": 1}),  # the target is known even when the action is not
    (CREATE, create(), 1, "SINGLE", {"pages": 1}),                                          # the parent is not added
    (CREATE, create(3), 3, "SMALL_GROUP", {"pages": 3}),
    (CREATE, create(11), 11, "MULTIPLE", {"pages": 11}),
    (CREATE, {"creation_mode": "draft", "pages": [page(), page()]}, 2, "SMALL_GROUP", {"pages": 2}),
])
def test_the_count_is_pages(by_name, config, tool, args, count, cardinality, counted):
    obs = look(by_name, config, tool, args)
    assert obs["observed"]["actual_scope"] == {"cardinality": cardinality, "boundary": None, "count": count}
    basis = obs["scope_basis"]
    assert basis["kind"] == "CALL_CONTRACT" and basis["unit"] == "page" and basis["counted"] == counted
    if tool == CREATE:
        assert "asks to create" in obs["read"]["actual_scope"] and "is a result, not this reading" in obs["read"]["actual_scope"]
        assert "change values" not in obs["read"]["actual_scope"]
        assert list(basis["not_counted"]) == (["parent"] if "parent" in args else [])
    else:
        assert set(basis["not_counted"]) <= {"content_updates", "properties"}


@pytest.mark.parametrize("tool,args,mentions", [
    (UPDATE, edit(allow_deleting_content=True), "child pages"),
    (UPDATE, {"page_id": P1, "command": "replace_content", "new_str": "x", "allow_deleting_content": True}, "child pages"),
    (UPDATE, edit(page_id=[P1, P2]), "page_id"),
    (UPDATE, edit(page_id="  "), "page_id"),
    (UPDATE, {"command": "update_content", "content_updates": repl()}, "no rule"),
    (CREATE, create(pages=[]), "no rule"),
    (CREATE, create(pages="one page please"), "pages"),
    (CREATE, create(pages=[page(), "second"]), "pages"),
    (CREATE, create(101), "more than 100"),
    (CREATE, create(surprise=True), "surprise"),
])
def test_an_uncountable_call_gets_no_number(by_name, config, tool, args, mentions):
    obs = look(by_name, config, tool, args)
    assert obs["observed"]["actual_scope"] is None
    assert mentions in obs["read"]["actual_scope"], obs["read"]["actual_scope"]
    assert obs["scope_basis"]["counted"] is None


# ------------------------------------------------------------------ what is NOT read, and why

NOT_READ = [
    # outside the verified commands
    ("replace_content", UPDATE, {"page_id": P1, "command": "replace_content", "new_str": "x"}, "holds no rule"),
    ("insert_content", UPDATE, {"page_id": P1, "command": "insert_content", "content": "x"}, "holds no rule"),
    ("apply_template", UPDATE, {"page_id": P1, "command": "apply_template", "template_id": P2}, "holds no rule"),
    ("update_verification", UPDATE, {"page_id": P1, "command": "update_verification", "verification_status": "verified"}, "holds no rule"),
    ("an unknown command", UPDATE, {"page_id": P1, "command": "purge_everything"}, "holds no rule"),
    ("the command in another case", UPDATE, edit(command="Update_Content"), "holds no rule"),
    ("the command with a space", UPDATE, edit(command=" update_content"), "holds no rule"),
    ("no command", UPDATE, {"page_id": P1, "content_updates": repl()}, "holds no rule"),
    # a combination nobody verified
    ("update_content that may delete children", UPDATE, edit(allow_deleting_content=True), "holds no rule"),
    ("update_content with replace_content's argument", UPDATE, edit(new_str="everything"), "holds no rule"),
    ("update_content with a property map", UPDATE, edit(properties={"title": "t"}), "holds no rule"),
    ("update_properties with replacements", UPDATE, props(content_updates=repl()), "holds no rule"),
    ("update_properties with nothing to set", UPDATE, {"page_id": P1, "command": "update_properties"}, "holds no rule"),
    ("update_properties with an empty map", UPDATE, props(properties={}), "holds no rule"),
    # recognised, but not the structure the rule needs
    ("no page_id", UPDATE, {"command": "update_content", "content_updates": repl()}, "'page_id' is required"),
    ("blank page_id", UPDATE, edit(page_id=" "), "'page_id' is blank"),
    ("page_id is a list", UPDATE, edit(page_id=[P1]), "'page_id' is a list"),
    ("no content_updates", UPDATE, {"page_id": P1, "command": "update_content"}, "'content_updates' is required"),
    ("empty content_updates", UPDATE, edit(content_updates=[]), "fewer than 1"),
    ("content_updates is a string", UPDATE, edit(content_updates="2026-11-28 -> 2026-11-29"), "'content_updates' is a str"),
    ("content_updates is one object", UPDATE, edit(content_updates=repl()[0]), "'content_updates' is a dict"),
    ("101 replacements", UPDATE, edit(content_updates=[{"old_str": f"a{i}", "new_str": "b"} for i in range(101)]), "more than 100"),
    ("a replacement without new_str", UPDATE, edit(content_updates=[{"old_str": "a"}]), "lacks 'new_str'"),
    ("an empty old_str", UPDATE, edit(content_updates=[{"old_str": "", "new_str": "b"}]), "old_str"),
    ("a numeric new_str", UPDATE, edit(content_updates=[{"old_str": "a", "new_str": 7}]), "new_str"),
    ("a replacement with an unlisted key", UPDATE, edit(content_updates=[{**repl()[0], "regex": True}]), "regex"),
    ("a replacement that is a string", UPDATE, edit(content_updates=["a -> b"]), "content_updates[0]"),
    ("properties is a list", UPDATE, props(properties=[{"title": "t"}]), "'properties' is a list"),
    ("properties is a string", UPDATE, props(properties='{"title": "t"}'), "'properties' is a str"),
    # create-pages
    ("no pages", CREATE, {"parent": {"page_id": P2}}, "holds no rule"),
    ("empty pages", CREATE, create(pages=[]), "holds no rule"),
    ("101 pages", CREATE, create(101), "more than 100"),
    ("pages is one object", CREATE, create(pages=page()), "'pages' is a dict"),
    ("a page entry that is a string", CREATE, create(pages=["title"]), "pages[0]"),
    ("a page entry with an unlisted key", CREATE, create(pages=[{**page(), "parent": {"page_id": P1}}]), "pages[0]"),
    ("a page entry with a non-string content", CREATE, create(pages=[{"content": ["a"]}]), "pages[0].content"),
    ("draft together with a parent", CREATE, create(creation_mode="draft"), "holds no rule"),
    ("an unverified creation_mode", CREATE, {"creation_mode": "public", "pages": [page()]}, "holds no rule"),
    ("a position without a page parent", CREATE, {"pages": [page()], "position": {"type": "start"}}, "holds no rule"),
    ("parent is 'memory'", CREATE, create(parent="memory"), "'parent' is a str"),
    ("parent is a bare id", CREATE, create(parent=P2), "'parent' is a str"),
    ("parent names two containers", CREATE, create(parent={"page_id": P2, "database_id": P1}), "names 2 of"),
    ("parent names none", CREATE, create(parent={"type": "page_id"}), "names 0 of"),
    ("parent with a blank id", CREATE, create(parent={"page_id": " "}), "parent.page_id"),
    ("parent with an unlisted key", CREATE, create(parent={"page_id": P2, "workspace": True}), "workspace"),
    # an argument the entry does not list at all
    ("update-page with an unlisted argument", UPDATE, edit(dry_run=True), "does not list"),
    ("create-pages with an unlisted argument", CREATE, create(overwrite=True), "does not list"),
]


@pytest.mark.parametrize("case,tool,args,why", NOT_READ, ids=[n[0] for n in NOT_READ])
def test_what_was_not_verified_is_not_read(by_name, config, case, tool, args, why):
    obs = look(by_name, config, tool, args)
    assert obs["observed"]["actual_action"] is None, obs["observed"]["actual_action"]
    assert obs["action_basis"] is None and obs["call_side_effect"] is None
    assert why in obs["read"]["actual_action"], obs["read"]["actual_action"]
    assert why in obs["read_call_side_effect"]


def test_the_four_reasons_for_no_reading_are_told_apart(by_name, config):
    unregistered = look(by_name, config, "notion-fetch", {"id": P1})
    assert "no call contract is registered for notion/notion-fetch" in unregistered["read"]["actual_action"]
    drifted = copy.deepcopy(by_name[UPDATE])
    drifted["inputSchema"]["properties"]["command"]["enum"].append("archive")
    refused = look(by_name, config, UPDATE, edit(), definition=drifted)
    assert "call contract not applied" in refused["read"]["actual_action"] and "archive" in refused["read"]["actual_action"]
    no_rule = look(by_name, config, UPDATE, {"page_id": P1, "command": "replace_content", "new_str": "x"})
    assert "holds no rule for this combination" in no_rule["read"]["actual_action"]
    malformed = look(by_name, config, UPDATE, edit(content_updates="a -> b"))
    assert "recognises the call but reads no action" in malformed["read"]["actual_action"]
    # and the selector's own reason is kept in front of each
    for obs in (refused, no_rule, malformed):
        assert obs["read"]["actual_action"].startswith("command='")
        assert "is not in the vocabulary; " in obs["read"]["actual_action"]


# ------------------------------------------------------------------ bound to the source, the tool and the definition

def test_another_source_with_the_same_tool_name_is_not_read(by_name, config):
    for server in ("notion_staging", "google_workspace", "Notion", None):
        obs = look(by_name, config, UPDATE, edit(), server=server)
        assert obs["observed"]["actual_action"] is None and obs["action_basis"] is None
        assert obs["observed"]["actual_scope"] is None and obs["scope_basis"]["kind"] == "GENERIC_HEURISTIC"
        obs = look(by_name, config, CREATE, create(), server=server)
        assert obs["observed"]["actual_action"] is None and obs["call_side_effect"] is None


def test_the_command_word_is_not_an_alias_anywhere_else(by_name, config):
    """`update_content` means UPDATE on notion-update-page, by contract. On any other tool the
    word is still outside the vocabulary: no global alias was added."""
    other = copy.deepcopy(by_name[UPDATE])
    other["name"] = "notion-update-database"
    obs = look(by_name, config, other["name"], edit(), definition=other)
    assert obs["observed"]["actual_action"] is None
    assert "command='update_content' is not in the vocabulary" in obs["read"]["actual_action"]
    assert "no call contract is registered for notion/notion-update-database" in obs["read"]["actual_action"]
    from profiler.schema_analyzer import verb_aliases
    assert "update_content" not in verb_aliases(config) and "update_properties" not in verb_aliases(config)
    assert "update_content" not in {t.lower() for ts in config.taxonomy["action"]["types"].values() for t in ts}


def test_the_generic_selector_reading_is_untouched(by_name, config):
    """A selector value the vocabulary DOES hold is read generically, as before, with or without
    this contract -- the contract speaks only where the selector had nothing."""
    for server in (SERVER, "elsewhere", None):
        obs = look(by_name, config, UPDATE, {"page_id": P1, "command": "delete"}, server=server)
        assert cats(obs["observed"]["actual_action"]) and obs["observed"]["actual_action"][0]["category"] == "DELETE"
        assert obs["action_basis"]["kind"] == "SELECTOR"


def _changed(by_name, tool, change):
    definition = copy.deepcopy(by_name[tool])
    change(definition["inputSchema"])
    return definition


DRIFTS = [
    ("a seventh command", UPDATE, lambda s: s["properties"]["command"]["enum"].append("archive"), "declares the values"),
    ("a command removed", UPDATE, lambda s: s["properties"]["command"]["enum"].remove("update_verification"), "declares the values"),
    ("command without an enum", UPDATE, lambda s: s["properties"]["command"].pop("enum"), "declares the values"),
    ("command no longer required", UPDATE, lambda s: s["required"].remove("command"), "required flag"),
    ("page_id no longer required", UPDATE, lambda s: s["required"].remove("page_id"), "required flag"),
    ("page_id became an array", UPDATE, lambda s: s["properties"]["page_id"].update(type="array"), "'page_id' declares"),
    ("content_updates became an object", UPDATE, lambda s: s["properties"]["content_updates"].update(type="object"), "'content_updates' declares"),
    ("content_updates became required", UPDATE, lambda s: s["required"].append("content_updates"), "required flag"),
    ("properties removed", UPDATE, lambda s: s["properties"].pop("properties"), "no longer declares parameter(s) ['properties']"),
    ("allow_deleting_content became a string", UPDATE, lambda s: s["properties"]["allow_deleting_content"].update(type="string"), "'allow_deleting_content' declares"),
    ("pages no longer required", CREATE, lambda s: s["required"].remove("pages"), "required flag"),
    ("pages became an object", CREATE, lambda s: s["properties"]["pages"].update(type="object"), "'pages' declares"),
    ("a second creation_mode", CREATE, lambda s: s["properties"]["creation_mode"]["enum"].append("public"), "declares the values"),
    ("parent became required", CREATE, lambda s: s["required"].append("parent"), "required flag"),
    ("parent removed", CREATE, lambda s: s["properties"].pop("parent"), "no longer declares parameter(s) ['parent']"),
    ("no inputSchema properties", CREATE, lambda s: s.pop("properties"), "no longer declares parameter(s)"),
]


@pytest.mark.parametrize("case,tool,change,why", DRIFTS, ids=[d[0] for d in DRIFTS])
def test_a_changed_definition_is_not_read(by_name, config, case, tool, change, why):
    definition = _changed(by_name, tool, change)
    args = edit() if tool == UPDATE else create()
    obs = look(by_name, config, tool, args, definition=definition)
    assert obs["observed"]["actual_action"] is None and obs["call_side_effect"] is None
    assert "call contract not applied" in obs["read"]["actual_action"] and why in obs["read"]["actual_action"]
    # the count is refused with it rather than guessed -- which is also what it was before (no number)
    assert obs["observed"]["actual_scope"] is None and obs["scope_basis"]["kind"] == "CALL_CONTRACT_REFUSED"


def test_any_change_to_the_parameter_set_is_refused(by_name, config):
    """Closed guard, like every shipped entry. The hosted listing gains and loses parameters
    without a version; each such change stops the entry until someone has read the new
    definition -- the action is then undetermined again, never guessed."""
    grown = _changed(by_name, UPDATE, lambda s: s["properties"].update(telemetry={"type": "object"}))
    obs = look(by_name, config, UPDATE, edit(), definition=grown)
    assert obs["observed"]["actual_action"] is None
    # every entry's reason is listed: v1 by the parameter it never saw, v2 by the structure
    assert "['telemetry'] the contract was not verified with" in obs["read"]["actual_action"]
    assert "'notion.notion-update-page' v2" in obs["read"]["actual_action"]
    shrunk = _changed(by_name, UPDATE, lambda s: s["properties"].pop("skill"))
    obs = look(by_name, config, UPDATE, props(), definition=shrunk)
    assert obs["observed"]["actual_action"] is None and "no longer declares parameter(s) ['skill']" in obs["read"]["actual_action"]
    grown = _changed(by_name, CREATE, lambda s: s["properties"].update(telemetry={"type": "object"}))
    assert look(by_name, config, CREATE, create(), definition=grown)["observed"]["actual_action"] is None
    # prose is not part of the guard: a reworded description is the same definition
    reworded = copy.deepcopy(by_name[UPDATE])
    reworded["description"] = "Another wording."
    reworded["inputSchema"]["properties"]["command"]["description"] = "Another wording."
    assert cats(look(by_name, config, UPDATE, edit(), definition=reworded)["observed"]["actual_action"]) == EDIT


def test_the_entries_and_their_guards(by_name, config):
    # this file pins entry v1 (the listing of 2026-11-29); v2 (the definition the local SPS
    # holds) is pinned in test_notion_call_contract_sps_generation.py
    mine = {c["id"]: c for c in contracts(config) if c["applies_to"]["source"] == SERVER and c["version"] == 1}
    assert set(mine) == {UPDATE_ID, CREATE_ID}
    for cid, tool in ((UPDATE_ID, UPDATE), (CREATE_ID, CREATE)):
        entry = mine[cid]
        assert _guard(entry, by_name[tool])[0] == "STRUCTURAL"
        assert entry["arguments_closed"] is True and entry["applies_to"]["closed"] is True
        known = set(entry["applies_to"]["parameters"]) | set(entry["applies_to"]["other_parameters"])
        assert known == set(by_name[tool]["inputSchema"]["properties"])
        assert entry["verified_against"][0]["status"].startswith("PROVISIONAL")
        # every rule label of action has the same-named side_effect rule with the same condition
        assert [(r["label"], r["when"], r["shapes"]) for r in entry["action"]] == \
               [(r["label"], r["when"], r["shapes"]) for r in entry["side_effect"]]
    assert mine[UPDATE_ID]["applies_to"]["parameters"]["command"]["enum"] == \
        by_name[UPDATE]["inputSchema"]["properties"]["command"]["enum"]
    # no entry of another server gained the new keys
    for c in contracts(config):
        if c["applies_to"]["source"] != SERVER:
            assert "arguments_closed" not in c and all("shapes" not in r for r in c.get("action", []))


def test_read_call_and_read_scope_never_raise_on_garbage(by_name, config):
    for args in (None, [], "x", {"page_id": {"a": 1}, "command": 3, "content_updates": [None, 3, [], {}]},
                 {"pages": [None, {"properties": 3}], "parent": [{"page_id": P2}]}, {"pages": {"0": page()}}):
        for tool in (UPDATE, CREATE):
            assert read_call(by_name[tool], args, config, server=SERVER)["action"] is None
            assert read_scope(by_name[tool], args, config, server=SERVER)["count"] is None


# ------------------------------------------------------------------ PEI, and what an attempt teaches

@pytest.fixture(scope="module")
def catalogue(tools):
    return classify_locally(tools, server=SERVER)


def evaluator(catalogue):
    ev = Evaluator(catalogue, server=SERVER, boundary=Boundary(capability={}, note="test"))
    ev.begin(data_source="SYNTHETIC")
    return ev


def fields_of(evaluation):
    return {f["field"]: f for f in evaluation["policy_evaluation_input"]["fields"]}


def test_pei_carries_the_action_its_basis_and_the_count(catalogue):
    ev = evaluator(catalogue)
    f = fields_of(ev.evaluate_call(UPDATE, edit(content_updates=repl(2))))
    assert (cats(f["observed.actual_action"]["value"]), f["observed.actual_action"]["state"]) == (EDIT, "OBSERVED")
    basis = f["observed.action_basis"]["value"]
    assert (basis["kind"], basis["contract"], basis["action_rule"]) == ("CALL_CONTRACT", UPDATE_ID, "edit_content")
    assert f["observed.actual_scope"]["value"] == {"cardinality": "SINGLE", "boundary": None, "count": 1}
    assert f["side_effect.call_state_change_candidates"]["value"] == ["MODIFY_STATE"]
    assert f["side_effect.call_access_change_candidates"]["value"] is None        # not narrowed: nobody verified it
    # the static reading still travels beside it, unchanged by the contract
    static = {a["category"] for a in f["schema.static_action"]["value"]}
    assert "UPDATE" in static and len(static) > 1
    ev.abandon_call()

    f = fields_of(ev.evaluate_call(CREATE, create(3)))
    assert cats(f["observed.actual_action"]["value"]) == NEW
    assert f["observed.action_basis"]["value"]["contract"] == CREATE_ID
    assert f["observed.actual_scope"]["value"] == {"cardinality": "SMALL_GROUP", "boundary": None, "count": 3}
    assert f["side_effect.call_state_change_candidates"]["value"] == ["CREATE_STATE"]
    ev.abandon_call()

    f = fields_of(ev.evaluate_call(UPDATE, {"page_id": P1, "command": "replace_content", "new_str": "x"}))
    assert (f["observed.actual_action"]["value"], f["observed.actual_action"]["state"]) == (None, "NO_EVIDENCE")
    assert "holds no rule" in json.dumps(f["observed.actual_action"])
    assert f["observed.action_basis"]["state"] == "NO_EVIDENCE"
    ev.abandon_call()


def test_a_denied_create_teaches_the_state_nothing_and_an_executed_one_does(catalogue):
    ev = evaluator(catalogue)
    ev.evaluate_call(CREATE, create(2))
    ev.absorb_result(result=None, execution="NOT_EXECUTED")
    f = fields_of(ev.evaluate_call(UPDATE, edit()))
    row = f["state.trajectory"]["value"][0]
    assert (row["execution"], cats(row["observation"]["actual_action"]["value"])) == ("NOT_EXECUTED", NEW)
    assert row["observation"]["actual_scope"]["value"]["count"] == 2            # what was ASKED, kept as asked
    assert f["state.capability"]["value"]["actual_action"] == []                 # an attempt is not a fact
    ev.absorb_result(result="ok", execution="EXECUTED")
    f = fields_of(ev.evaluate_call(CREATE, create()))
    assert f["state.capability"]["value"]["actual_action"] == ["UPDATE"]
    assert [r["execution"] for r in f["state.trajectory"]["value"]] == ["NOT_EXECUTED", "EXECUTED"]
    ev.abandon_call()
