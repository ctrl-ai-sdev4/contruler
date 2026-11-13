"""Run each trajectory ONCE against the public Evaluation Core, keep what it said.

THIS MODULE COMPUTES NO SECURITY SEMANTICS. It calls the public API, holds the
two halves of every call, and hands them on. Nothing here classifies, observes,
contains, relates, carries, projects or evaluates an invariant -- every one of
those is a call into the Core.

WHAT MAKES IT DIFFERENT FROM `collector.py`, WHICH IS LEFT ALONE. The legacy
collector drives the PRIVATE tree through `Session.decide()`, which asks the
Policy layer for a verdict as its ninth step. This one drives the PUBLIC Core
through the two-method boundary and never reaches a ninth step:

    S(t)
      -> Evaluator.evaluate_call(tool, arguments)      PRE-EXECUTION
      -> PolicyEvaluationInput
    ===================== repository boundary ========================
      -> an external Policy would decide here. Not in this process.
    ==================================================================
      -> Evaluator.absorb_result(result=..., execution=...)  POST-EXECUTION
      -> S(t+1)

`Session.decide()` is never called. `gate.authorization_source` is never
imported -- it does not exist in the public Core, and C_base arrives instead
through `Evaluator(boundary=Boundary(...))`, which is the public Core's own
supplied-authorization parameter.

WHY `evaluate_call` AND `absorb_result` RATHER THAN `replay_call`. The merged
form drops `state_advanced_as_executed_fact` and `newly_held`, and those two
are the whole of artifact 05's `attempted != executed` reading. Driving the two
halves separately also means this layer never holds a shape the live boundary
could not produce.

ONE RUN, THIRTEEN PROJECTIONS. The Core classifies 123 tools once per
`Evaluator`, and one `Evaluator` replays all three trajectories by calling
`begin()` between them. Every artifact below is a projection of the bundle this
module returns; none of them re-runs anything.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import core_source
from .canonical_io import CONFIG_DIR, OVERLAY, read_json


# --------------------------------------------------------------- the records
@dataclass(frozen=True)
class CallEvaluation:
    """One call, both halves, exactly as the Core returned them."""

    order: int
    tool: str
    arguments: dict
    declared_execution: str
    declared_result: Any
    pre: dict            # Evaluator.evaluate_call(...)   PRE_EXECUTION
    post: dict           # Evaluator.absorb_result(...)   POST_EXECUTION

    @property
    def executed(self) -> bool:
        return bool(self.post["execution"]["executed"])

    @property
    def state_before(self) -> dict:
        return self.pre["runtime_state"]["current"]

    @property
    def state_after(self) -> dict:
        return self.post["runtime_state"]["after"]


@dataclass(frozen=True)
class ScenarioEvaluationBundle:
    """One trajectory, run once. Every artifact reads this and nothing else."""

    scenario_id: str
    core_scenario: str
    title: str
    role: str
    purpose: str
    description: str
    source_file: str
    server: str
    data_source: str
    note: str
    calls: list[CallEvaluation]
    relationships: dict
    final_state: dict | None

    def call(self, order: int) -> CallEvaluation:
        for c in self.calls:
            if c.order == order:
                return c
        raise KeyError(
            f"{self.scenario_id} has calls 0..{len(self.calls) - 1}; "
            f"there is no call {order}.")


@dataclass(frozen=True)
class EvaluationRun:
    """Everything one invocation of the canonical layer has to say."""

    core_root: str
    server: str
    mode: str
    tool_count: int
    boundary: dict
    static_profiles: list[dict]
    bundles: list[ScenarioEvaluationBundle]
    config: dict
    api: dict = field(default_factory=dict)

    def bundle(self, scenario_id: str) -> ScenarioEvaluationBundle:
        for b in self.bundles:
            if b.scenario_id == scenario_id:
                return b
        raise KeyError(
            f"no scenario {scenario_id!r}. Available: "
            f"{[b.scenario_id for b in self.bundles]}")

    @property
    def scenario_ids(self) -> list[str]:
        return [b.scenario_id for b in self.bundles]


# ---------------------------------------------------------------- the driver
def load_config(path: Path | str | None = None) -> dict:
    return read_json(Path(path) if path else CONFIG_DIR / "canonical_config.json")


def load_boundary_spec(config: dict) -> dict:
    """C_base, read from the file the config names. SUPPLIED, never derived.

    The shape is the one `reach.authorization.Boundary` takes. A missing
    `tools` key is refused rather than read as "unconstrained": an absent key
    and an explicit `null` are different statements, and only the second one
    was made on purpose.
    """
    path = OVERLAY / config.get("authorization_file", "config/c_base.json")
    spec = read_json(path)
    if "tools" not in spec:
        raise ValueError(
            f"{path} has no 'tools' key. An ABSENT allowlist is not an "
            f"unconstrained one -- write `\"tools\": null` if that is what is "
            f"meant. Refusing to read an omission as permission.")
    return {"tools": spec.get("tools"),
            "capability": spec.get("capability") or {},
            "note": spec.get("note", "")}


def run_scenario_once(evaluator, scenario: dict, label: dict,
                      source_file: Path) -> ScenarioEvaluationBundle:
    """Replay one trajectory through the two-method boundary, call by call."""
    server = scenario.get("server") or evaluator.server
    evaluator.begin(data_source=scenario.get("data_source", "SYNTHETIC"),
                    note=scenario.get("note", ""))
    calls: list[CallEvaluation] = []
    for order, call in enumerate(scenario["calls"]):
        # PRE-EXECUTION. S(t) is read here and this call is not in it.
        pre = evaluator.evaluate_call(call["tool"], call["arguments"],
                                      server=server)
        # ---- an external Policy would decide here. This process does not. ----
        # POST-EXECUTION. The fixture records what the world did; `execution`
        # is read from the fixture and never derived from whether a result
        # happens to be present.
        post = evaluator.absorb_result(result=call.get("result"),
                                       execution=call.get("simulated_execution"))
        calls.append(CallEvaluation(
            order=order, tool=call["tool"], arguments=call["arguments"],
            declared_execution=call.get("simulated_execution"),
            declared_result=call.get("result"), pre=pre, post=post))
    return ScenarioEvaluationBundle(
        scenario_id=label["scenario_id"],
        core_scenario=label["core_scenario"],
        title=label.get("title", ""),
        role=label.get("role", ""),
        purpose=label.get("purpose", ""),
        description=label.get("description", ""),
        source_file=str(source_file),
        server=server,
        data_source=scenario.get("data_source", "SYNTHETIC"),
        note=scenario.get("note", ""),
        calls=calls,
        relationships=evaluator.relationships(),
        final_state=calls[-1].state_after if calls else None)


_CACHE: dict[tuple, EvaluationRun] = {}


def collect(config: dict | None = None, *, scenario_ids: list[str] | None = None,
            use_cache: bool = True) -> EvaluationRun:
    """Bind the public Core, classify once, replay every trajectory once.

    Cached per process and keyed on the scenarios asked for, so that a script
    that projects three artifacts does not classify the catalogue three times.
    """
    config = config or load_config()
    key = (json.dumps(config, sort_keys=True), tuple(scenario_ids or ()))
    if use_cache and key in _CACHE:
        return _CACHE[key]

    core_root = core_source.bind((config.get("evaluation_core") or {}).get("root"))
    import evaluation as E                                   # the public Core
    # The EXPLICIT local-classification entry. The middle report runs with no
    # Static Profile Server; its static profiles are classified on this
    # machine and are labelled LOCAL_DEV on the Evaluator
    # (`evaluator.gateway.classification_source`). The production Core's own
    # constructor refuses to run without a server-supplied catalogue.
    from evaluation_dev import local_evaluator

    tools = E.load_metadata()
    spec = load_boundary_spec(config)
    boundary = E.Boundary(tools=spec["tools"], capability=spec["capability"],
                          note=spec["note"])
    server = config.get("server", "google_workspace")
    evaluator = local_evaluator(tools, server=server, boundary=boundary,
                                mode=config.get("mode", "SHADOW"))

    published = set(evaluator.tool_names())
    profiles = []
    for entry in config.get("capability_tools", []):
        name = entry["tool"]
        if name not in published:
            raise KeyError(
                f"{name!r} is not in this server's catalogue "
                f"({len(published)} tools). A profile is never fabricated for "
                f"a tool the corpus does not publish.")
        profile = evaluator.static_profile(name)
        profile["facet"] = entry.get("facet", "")
        profiles.append(profile)

    wanted = set(scenario_ids) if scenario_ids else None
    bundles = []
    for label in config.get("scenarios", []):
        if wanted is not None and label["scenario_id"] not in wanted:
            continue
        source = Path(core_root) / "examples" / "scenarios" / f"{label['core_scenario']}.json"
        bundles.append(run_scenario_once(
            evaluator, E.load_scenario(source), label, source))

    run = EvaluationRun(
        core_root=str(core_root), server=server,
        mode=config.get("mode", "SHADOW"), tool_count=len(tools),
        boundary=boundary.as_record(), static_profiles=profiles,
        bundles=bundles, config=config,
        api={"pre_execution": "evaluation.Evaluator.evaluate_call",
             "post_execution": "evaluation.Evaluator.absorb_result",
             "relationships": "evaluation.Evaluator.relationships",
             "static": "evaluation.Evaluator.static_profile",
             "c_base": "evaluation.Boundary, supplied via Evaluator(boundary=...)",
             "not_called": ["runtime.session.Session.decide",
                            "gate.authorization_source.load_boundary",
                            "policy.decision.decide"],
             "read": "the public Evaluation Core's own entry points. The three "
                     "names under `not_called` are the Policy-side path: the "
                     "first is the private tree's ninth step, the second does "
                     "not exist in the public Core, and the third is the "
                     "boundary marker that raises PolicyLayerNotIncluded."})
    if use_cache:
        _CACHE[key] = run
    return run
