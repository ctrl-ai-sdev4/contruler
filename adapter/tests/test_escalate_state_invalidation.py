"""TC-002 4-A-1: changed-and-restored inputs cannot reuse painted page receipts."""

import logging

import pytest

from test_escalate_renderer import Renderer
from test_escalate_page_navigation import exercise, DOWN, UP, assert_closed
from test_escalate_page_approval import to_last_page
from hermes_cli.cli_approval_page_review import ApprovalRequestState


@pytest.fixture(scope="module")
def renderer():
    return Renderer()


DICT_CASES = (
    "ior_title", "ior_command", "ior_description", "ior_choices", "update", "reinitialize",
    "pop_command", "pop_description", "pop_title", "pop_choices", "pop_require_complete_display",
    "del_command", "del_description", "del_title", "del_choices", "del_require_complete_display",
    "popitem", "clear", "setdefault", "pop_approval_page_review", "del_approval_page_review",
)
CHOICE_CASES = (
    "append_pop", "extend_delete", "insert_delete", "index_assignment", "slice_assignment",
    "index_delete", "slice_delete", "remove_insert", "clear_extend", "iadd_delete",
    "imul_restore", "reverse_restore", "sort_restore",
)


def prepare(d, case):
    if case == "popitem":
        # Make a source field the last key before collecting any display receipts.
        d.state["title"] = d.state.pop("title")
    elif case == "setdefault":
        # Missing title is valid (the normal default title renders). Its insertion
        # must itself invalidate, even though there is no old dict value to compare.
        del d.state["title"]
    d.repaint()


def change_and_restore(state, case):
    if case.startswith("ior_"):
        key = case.removeprefix("ior_")
        old = state[key]
        state |= {key: ["once", "deny", "view"] if key == "choices" else "replacement"}
        state |= {key: old}
    elif case in ("update", "reinitialize"):
        old = state["title"]
        mutate = state.update if case == "update" else state.__init__
        mutate(title="replacement")
        mutate(title=old)
    elif case.startswith("pop_"):
        key = case.removeprefix("pop_")
        old = state.pop(key)
        state[key] = old
    elif case.startswith("del_"):
        key = case.removeprefix("del_")
        old = state[key]
        del state[key]
        state[key] = old
    elif case == "popitem":
        key, old = state.popitem()
        assert key == "title"
        state[key] = old
    elif case == "clear":
        old = dict(state)
        state.clear()
        state.update(old)
    elif case == "setdefault":
        assert state.setdefault("title", "replacement") == "replacement"
        del state["title"]
    else:
        choices = state["choices"]
        old = list(choices)
        if case == "append_pop":
            choices.append("temporary")
            assert choices.pop() == "temporary"
        elif case == "extend_delete":
            choices.extend(["temporary"])
            del choices[-1:]
        elif case == "insert_delete":
            choices.insert(0, "temporary")
            del choices[0]
        elif case == "index_assignment":
            choices[0] = "temporary"
            choices[0] = old[0]
        elif case == "slice_assignment":
            choices[:] = ["deny", "once"]
            choices[:] = old
        elif case == "index_delete":
            del choices[0]
            choices.insert(0, old[0])
        elif case == "slice_delete":
            del choices[:]
            choices[:] = old
        elif case == "remove_insert":
            choices.remove("once")
            choices.insert(0, "once")
        elif case == "clear_extend":
            choices.clear()
            choices.extend(old)
        elif case == "iadd_delete":
            state["choices"] += ["temporary"]
            assert state["choices"] is choices
            del state["choices"][-1]
        elif case == "imul_restore":
            state["choices"] *= 2
            assert state["choices"] is choices
            state["choices"][:] = old
        elif case == "reverse_restore":
            choices.reverse()
            choices.reverse()
        elif case == "sort_restore":
            choices.sort()
            choices[:] = old
        else:
            raise AssertionError("unknown mutation case")
        assert state["choices"] == old


@pytest.mark.parametrize("case", DICT_CASES + CHOICE_CASES)
@pytest.mark.parametrize("review_again", [False, True], ids=["old_receipts_blocked", "fresh_review_allows"])
def test_restored_values_need_new_actual_page_review(renderer, case, review_again):
    observed = {}
    def script(d):
        prepare(d, case)
        count = to_last_page(d)
        generation = d.review.generation
        token = d.review.request_id
        change_and_restore(d.state, case)
        observed.update(generation=d.review.generation, previous=generation,
                        receipts=d.review.receipts, same_token=d.review.request_id is token)
        if review_again:
            # clear/update can restore stale INTERNAL frame/index entries as well.
            # The existing navigation integrity check discards those entries.
            d.send(UP)
            d.repaint()
            assert d.state["approval_page_index"] == 0
            assert to_last_page(d) == count
            assert d.valid()
        else:
            d.repaint()  # a fresh current page never substitutes for all prior pages
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == ("once" if review_again else "display_incomplete")
    assert observed["generation"] > observed["previous"]
    assert observed["receipts"] == ()
    assert observed["same_token"]
    assert_closed(driver)


@pytest.mark.parametrize("case", ["setdefault", "pop_missing", "same_update", "ior_metadata", "extend_empty", "same_slice"])
def test_operations_that_do_not_change_approval_inputs_preserve_valid_review(renderer, case):
    def script(d):
        to_last_page(d)
        generation, receipts = d.review.generation, d.review.receipts
        if case == "setdefault":
            assert d.state.setdefault("title", "ignored") is d.state["title"]
        elif case == "pop_missing":
            assert d.state.pop("absent", None) is None
        elif case == "same_update":
            d.state.update(title=d.state["title"], choices=list(d.state["choices"]))
        elif case == "ior_metadata":
            d.state |= {"show_full": True}
        elif case == "extend_empty":
            d.state["choices"].extend([])
        else:
            d.state["choices"][:] = list(d.state["choices"])
        assert d.review.generation == generation
        assert d.review.receipts == receipts
        d.send("1")
    result, _, driver = exercise(renderer, script)
    assert result == "once"
    assert_closed(driver)


def test_incoming_list_alias_cannot_mutate_the_requests_choices(renderer):
    external = ["once", "deny"]
    def script(d):
        d.state["choices"] = external
        d.repaint()
        to_last_page(d)
        generation = d.review.generation
        external.append("temporary")
        assert d.state["choices"] == ["once", "deny"]
        assert d.review.generation == generation
        d.send("1")
    result, _, _ = exercise(renderer, script)
    assert result == "once"


def test_detached_choice_list_cannot_change_a_replacement_or_another_request(renderer):
    detached = []
    def first(d):
        detached.append(d.state["choices"])
        to_last_page(d)
        d.send("2")
    result, _, first_driver = exercise(renderer, first)
    assert result == "deny"
    def second(d):
        to_last_page(d)
        generation, receipts = d.review.generation, d.review.receipts
        detached[0].append("temporary")
        assert d.state["choices"] == ["once", "deny"]
        assert d.review.request_id is not first_driver.review.request_id
        assert (d.review.generation, d.review.receipts) == (generation, receipts)
        d.send("1")
    result, _, _ = exercise(renderer, second)
    assert result == "once"


def test_changes_and_restore_do_not_log_request_data(renderer, caplog, capsys):
    secret = "PRIVATE_ARGUMENT_POLICY_4A1"
    def script(d):
        to_last_page(d)
        change_and_restore(d.state, "ior_description")
        change_and_restore(d.state, "append_pop")
        d.send("2")
    with caplog.at_level(logging.DEBUG):
        result, _, driver = exercise(renderer, script, description=secret * 100)
    assert result == "deny"
    assert secret not in caplog.text
    assert secret not in "".join(capsys.readouterr())
    assert_closed(driver)


@pytest.mark.parametrize("case", ["ior_title", "clear", "append_pop"])
def test_deny_remains_available_after_invalidating_review(renderer, case):
    def script(d):
        to_last_page(d)
        change_and_restore(d.state, case)
        d.send("2")
    result, _, driver = exercise(renderer, script)
    assert result == "deny"
    assert_closed(driver)


def test_state_mutator_missing_key_and_empty_mapping_contracts():
    state = ApprovalRequestState()
    assert state.pop("missing", "fallback") == "fallback"
    with pytest.raises(KeyError):
        state.pop("missing")
    with pytest.raises(KeyError):
        del state["missing"]
    with pytest.raises(KeyError):
        state.popitem()
    state.clear()
    assert state.setdefault("title", "title") == "title"
    assert state.setdefault("title", "ignored") == "title"
    assert state.__ior__({"description": "policy"}) is state
    assert state["description"] == "policy"


@pytest.mark.parametrize("operation", ["append", "extend", "slice", "assignment", "reinitialize"])
def test_mutable_choice_elements_and_reinitialization_are_rejected_before_changes(renderer, operation):
    def script(d):
        to_last_page(d)
        generation, receipts = d.review.generation, d.review.receipts
        choices = d.state["choices"]
        with pytest.raises(TypeError, match="^approval_choices_"):
            if operation == "append":
                choices.append([])
            elif operation == "extend":
                choices.extend(["temporary", []])
            elif operation == "slice":
                choices[:] = ["once", []]
            elif operation == "assignment":
                d.state["choices"] = ["once", []]
            else:
                choices.__init__(d.state, ["deny"])
        assert d.state["choices"] is choices
        assert choices == ["once", "deny"]
        assert (d.review.generation, d.review.receipts) == (generation, receipts)
        d.send("1")
    result, _, _ = exercise(renderer, script)
    assert result == "once"  # the attempted mutation never changed the approved inputs


def test_failing_choice_iterable_never_commits_partial_changes(renderer):
    def script(d):
        to_last_page(d)
        generation, receipts = d.review.generation, d.review.receipts
        def broken():
            yield "temporary"
            raise ValueError("synthetic iterable failure")
        with pytest.raises(ValueError, match="synthetic iterable failure"):
            d.state["choices"].extend(broken())
        assert d.state["choices"] == ["once", "deny"]
        assert (d.review.generation, d.review.receipts) == (generation, receipts)
        d.send("1")
    result, _, _ = exercise(renderer, script)
    assert result == "once"


def test_popitem_removes_the_original_last_key_even_if_invalidation_adds_metadata():
    from hermes_cli.cli_approval_page_review import begin_review
    state = ApprovalRequestState(command="notice", description="policy", choices=["once", "deny"],
                                 require_complete_display=True, title="title")
    begin_review(state)
    state["title"] = state.pop("title")
    state.pop("approval_page_frame")
    state.pop("display_complete")
    generation = state["approval_page_review"].generation
    assert state.popitem() == ("title", "title")
    assert "title" not in state
    assert state["approval_page_review"].generation > generation
