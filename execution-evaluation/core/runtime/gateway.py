"""The runtime loop of contract section 7, as one replayable object.

    tool_t executes
      -> observe the result            identities produced, data categories
      -> update the runtime state      trajectory, capability, held identities
      -> compute reach for EVERY candidate
      -> the agent issues the next call
      -> observe the arguments         pre-execution
      -> compute the verdict
      -> SHADOW: record and forward regardless

Nothing here executes a tool. A `Trace` supplies both halves -- the arguments the
call was made with and the result it came back with -- and the loop reads them in
the order the live gate would: the arguments of call N are decided while only the
results of calls before N exist. That ordering is the one thing a replay can get
wrong invisibly, so it is the structure of this module rather than a convention.

The static layer is never run here. Profiles and the tool snapshot arrive
together, as the Static Profile Server supplied them (`SuppliedCatalogue`, the
connect-time step); the loop only reads them.
"""

from __future__ import annotations

from typing import Sequence

from profiler.identity import AmbiguousTool, by_identity, identity
from profiler.profile_forms import with_belief
from profiler.context import corpus_suppression
from profiler.edge import edge_belief
from profiler.flow import endpoint_profile
from profiler.relation import analyze_relation
from profiler.runtime import observe
from invariant.evaluator import load as load_invariants
from enforcement.interface import EXECUTED, NOT_ATTEMPTED

from .supplied import CatalogueRequired, SuppliedCatalogue
from .session import Session
from .trace import Trace


class Gateway:
    """One MCP server's supplied catalogue (profiles + tool snapshot), replayed
    over trajectories."""

    def __init__(self, catalogue: SuppliedCatalogue, config, policy: dict, *,
                 mode: str = "SHADOW", server: str | None = None,
                 content_evidence: bool = False) -> None:
        """`catalogue` is the ONE seam static input arrives by, and it is REQUIRED.

        It is a `runtime.supplied.SuppliedCatalogue`: the Static Profile
        Server's profiles (the `classify_tools` shape) together with the tool
        snapshot they were made for, as the supply layer accepted them and
        labelled with where they came from. The corpus suppression and the
        metadata index are computed here FROM THE SNAPSHOT THE SERVER SERVED,
        and both profile forms are indexed by `by_identity`. Nothing here
        classifies, re-derives or re-checks a profile: the catalogue is trusted
        as supplied (`runtime/supplied.py` says what little is checked).

        What this Gateway deliberately does NOT know: how the catalogue was
        obtained -- that HTTP exists, what a catalogue id is, how it is cached.
        `runtime_api/catalogue_supply.py` is the component that obtains one,
        and `profiler/local_dev.py` is the development path that builds one by
        classifying locally, labelled `LOCAL_DEV`.

        What this Gateway REFUSES: no catalogue (`None`), a bare list, an empty
        set. There is no local classification fallback: a missing profile is a
        failed evaluation, never a locally classified one. The static
        classifier (`profiler.classifier`) is not imported by this module.
        """
        if not isinstance(catalogue, SuppliedCatalogue):
            raise CatalogueRequired(
                "Gateway requires a runtime.supplied.SuppliedCatalogue, got "
                f"{type(catalogue).__name__}; the Runtime API supply layer builds one "
                "from the Static Profile Server, and development code uses "
                "evaluation_dev.local_evaluator / profiler.local_dev.classify_locally")
        if server is None:
            server = catalogue.server
        elif catalogue.server is not None and catalogue.server != server:
            raise CatalogueRequired(
                f"this catalogue was supplied for server {catalogue.server!r}, "
                f"not {server!r}")
        self.catalogue = catalogue
        #: The tool snapshot as the server served it: what the dynamic
        #: observation reads (inputSchema, descriptions, annotations, scopes).
        self.tools = list(catalogue.tools)
        self.config = config
        self.policy = policy
        self.mode = mode
        # Off unless asked for. The channel is the first thing in this project
        # that reads what a value SAYS, and it stays opt-in until
        # output/records/content_evidence_spec.json success_conditions have been
        # measured.
        self.content_evidence = content_evidence
        #: 2026-11-30. The administrator's sensitivity mapping this trajectory may
        #: use (profiler/trusted_sensitivity.for_company), or None. Set by the
        #: Runtime engine when the session is created; never by a call.
        self.trusted_sensitivity = None
        # The catalogue is ONE server's. `server` names it when the caller knows
        # it; raw `tools/list` metadata carries no server field, so it cannot be
        # read off the file and is never inferred.
        self.server = server
        self.suppression = corpus_suppression(self.tools)
        #: 2026-11-11 (multi-source sessions, overlay E2): the servers whose
        #: catalogues this Gateway holds, and each one's OWN corpus suppression.
        #: One server -> exactly the behaviour before (`suppression_for` answers
        #: `self.suppression` for it). A source added later never changes the
        #: suppression of a source already held: corpora are not merged.
        self.servers = [server]
        self._suppression_by_server = {server: self.suppression}
        self._catalogues_by_server = {server: catalogue}
        #: Where this catalogue came from (`SPS_CATALOGUE_1_1`,
        #: `SPS_RESOLVE_1_0` or `LOCAL_DEV`). Recorded because a measurement
        #: that cannot say which path produced it is not a measurement;
        #: nothing reads it to decide anything. There is no "LOCAL" value:
        #: this object never classifies.
        self.classification_source = catalogue.source
        classified = catalogue.entries
        # Both forms. The readable one carries fill_state and `possible`, which
        # containment and reach need; the belief one carries the per-axis beliefs
        # the relation features discount themselves by. Converting one into the
        # other would mean trusting a conversion; keeping both does not.
        self.invariants = load_invariants()
        # KEYED BY (server, tool), NOT BY NAME. `{entry["tool"]: entry}` kept
        # whichever entry came last when two servers published one name, so a
        # 227-tool union arrived here as 219 profiles and eight tools were
        # answered with another server's classification, silently.
        # `by_identity` is the canonical index and it REFUSES a real duplicate
        # rather than dropping one (the SuppliedCatalogue already did, and
        # already checked that tools and profiles cover each other).
        self.profiles = by_identity(classified)
        self.beliefs = by_identity(with_belief(classified))
        # The snapshot entry for each identity, qualified the same way the
        # profiles are (`server` on the entry / `_server` on the tool), so the
        # metadata index and the profile index agree on every tool's server.
        self._metadata_by_identity = by_identity(
            [{**t, "_server": t.get("_server", server)} for t in self.tools])

    def identify(self, tool, server: str | None = None) -> tuple[str | None, str]:
        """The (server, tool) key this catalogue holds for one call.

        EVERY lookup in this module and in `runtime/session.py` goes through
        here, so there is one place that decides what a call's identity is.

        The cases, and what each answers:

            A  a server is named          exact (server, tool)
            B  this Gateway names one     (self.server, tool)
            C  neither, one match         the single identity carrying that name
            D  neither, no match          LookupError
            E  neither, several matches   AmbiguousTool

        E IS THE POINT. `create_issue` is published by github and by gitlab with
        different classifications, so answering with either is answering a
        question nobody asked. `AmbiguousTool` is a `LookupError`, which the
        live gate already turns into `enforcement_state=DECISION_UNAVAILABLE`
        and does NOT forward in ENFORCE mode (`gate/stdio.py:391`). No new
        verdict and no new enforcement state is introduced to carry it.

        A tuple is accepted as well as a name, so a caller that already holds an
        identity does not have to take it apart to pass it back.
        """
        if isinstance(tool, tuple):
            server, tool = tool if server is None else (server, tool[1])
        if server and self.server and server not in self.servers:
            raise ValueError(
                f"this gateway holds {self.server!r} and the trace calls "
                f"{tool!r} on {server!r}")
        want = server or self.server
        if want is not None:                                     # cases A and B
            if (want, tool) in self.profiles:
                return (want, tool)
            # THE CATALOGUE DECLARED NO SERVER FOR THIS TOOL. Raw
            # google_workspace metadata carries no `_server` and the Gateway was
            # built without one, so every identity in it is (None, name) while
            # the trace still names the server it sent the call to. That name is
            # a claim this catalogue cannot check -- keying by it would invent an
            # identity the corpus never had. The pre-2026-10-06 code resolved by
            # name here and this keeps that, with the collision closed: the
            # fallback is reachable only when the catalogue holds the tool
            # UNLABELLED, and an unlabelled entry cannot collide with a labelled
            # one under a different server.
            if (None, tool) in self.profiles:
                return (None, tool)
            raise LookupError(f"no tool {tool!r} on server {want!r}")
        hits = [key for key in self.profiles if key[1] == tool]
        if not hits:                                             # case D
            raise LookupError(f"no tool named {tool!r}")
        if len(hits) > 1:                                        # case E
            servers = sorted(str(k[0]) for k in hits)
            raise AmbiguousTool(
                f"{tool!r} is published by {len(hits)} servers "
                f"({', '.join(servers)}); the call record must say which one "
                f"it was sent to")
        return hits[0]                                           # case C

    def suppression_for(self, server: str | None):
        """The corpus suppression of the catalogue that holds `server`.

        A server this Gateway was built with or `add_source`d answers with its
        OWN corpus' suppression; anything else (an unlabelled identity) with the
        first catalogue's, which is the single-source answer."""
        return self._suppression_by_server.get(server, self.suppression)

    def add_source(self, catalogue: SuppliedCatalogue, server: str) -> None:
        """Hold one more server's supplied catalogue (2026-11-11, overlay E2).

        The added profiles, beliefs and tool snapshot entries are indexed by the
        same (server, tool) identity as the first catalogue's; nothing already
        held is replaced, re-derived or re-keyed. Refused (CatalogueRequired /
        ValueError, nothing changed): not a SuppliedCatalogue, no server, a
        server already held, a catalogue supplied for another server, an entry
        whose identity is not on `server`, or any identity already held."""
        if not isinstance(catalogue, SuppliedCatalogue):
            raise CatalogueRequired("add_source requires a SuppliedCatalogue")
        if not isinstance(server, str) or not server:
            raise CatalogueRequired("add_source requires the server the catalogue was supplied for")
        if server in self.servers:
            raise ValueError(f"server {server!r} is already held by this gateway")
        if catalogue.server is not None and catalogue.server != server:
            raise CatalogueRequired(f"this catalogue was supplied for server {catalogue.server!r}, not {server!r}")
        classified = list(catalogue.entries)
        tools = [{**t, "_server": t.get("_server", server)} for t in catalogue.tools]
        profiles = by_identity(classified)
        beliefs = by_identity(with_belief(classified))
        metadata = by_identity(tools)
        wrong = sorted(str(k) for k in list(profiles) + list(metadata) if k[0] != server)
        if wrong:
            raise CatalogueRequired(f"identities not on server {server!r}: {wrong[:3]}")
        clash = sorted(str(k) for k in set(profiles) | set(metadata)
                       if k in self.profiles or k in self._metadata_by_identity)
        if clash:
            raise ValueError(f"identities already held: {clash[:3]}")
        self.profiles.update(profiles)
        self.beliefs.update(beliefs)
        self._metadata_by_identity.update(metadata)
        self.tools.extend(tools)
        self.servers.append(server)
        self._suppression_by_server[server] = corpus_suppression(list(catalogue.tools))
        self._catalogues_by_server[server] = catalogue

    def _metadata(self, event) -> dict:
        """This catalogue's raw `tools/list` entry for the event's tool.

        Resolved by identity rather than by name. Replaying one server's
        trajectory against another's catalogue is the mistake that quietly
        scored `create_branch` on github against gitlab's profile, and
        `identify` now refuses it instead of answering.
        """
        return self._metadata_by_identity[self.identify(event.tool, event.server)]

    # -- one call -----------------------------------------------------------

    def _endpoints(self, last_step: dict | None, last_tool, tool,
                   observation: dict) -> tuple[dict, dict] | None:
        """The folded source and target, or None when nothing precedes this call.

        Split out because two readers need the SOURCE endpoint and only one of
        them wants an edge. SEC-INV-04 asks what the agent is holding when it
        makes this call, and what it is holding came from the call BEFORE --
        the same object the edge scores, read for a different question.
        """
        if last_step is None or last_tool is None:
            return None
        # `sensitivity_evidence` travels with the static_profile rather than
        # inside it, so an endpoint rebuilt from static_profile alone arrives
        # with its types stripped and every category falls back to its baseline
        # -- which is the exact reading taxonomy/data.json structure says loses.
        # `identify` so that a caller holding a bare name (which is unambiguous
        # on a single-server catalogue) and one holding an identity both work.
        folded_source = endpoint_profile(self.beliefs[self.identify(last_tool)],
                                         last_step, self.config)
        folded_target = endpoint_profile(self.beliefs[self.identify(tool)],
                                         {"observation": observation}, self.config)
        source = {"tool": "source", "static_profile": folded_source["static_profile"],
                  "sensitivity_evidence": folded_source.get("sensitivity_evidence") or []}
        target = {"tool": "target", "static_profile": folded_target["static_profile"],
                  "sensitivity_evidence": folded_target.get("sensitivity_evidence") or []}
        return source, target

    def _edge(self, endpoints: tuple[dict, dict] | None) -> dict | None:
        if endpoints is None:
            return None
        source, target = endpoints
        return edge_belief({"source": "source", "target": "target", "qualifiers": [],
                            "features": analyze_relation(source, target, self.config)},
                           source, target, self.config)

    # -- the loop -----------------------------------------------------------

    def replay(self, trace: Trace, *, candidates: Sequence[str] | None = None,
               overlay: dict | None = None) -> dict:
        """Replay one session. `candidates` names the tools to compute reach for.

        None means none -- reach is not computed. `Gateway.every_tool` is the
        contract's answer and is what the harness passes when a case is about
        reach; it is not the default because 123 candidates at every state index
        is a cost a verdict run should not pay silently.

        The per-call work lives in `runtime/session.py` and is the SAME code the
        live gate runs. Two paths that decided one call differently would make
        the shadow record a record of the replay rather than of the gate.
        """
        session = Session(self, data_source=trace.data_source, note=trace.note)
        calls = []
        for event in trace:
            record = session.decide(event, overlay=overlay)
            # A CAPTURE IS A RECORD OF CALLS THAT HAPPENED. Replay decides
            # them again, but it is not re-running them and it did not stop
            # them: whatever verdict comes out now, the call in the capture
            # reached its server when it was recorded. PHASE 9C makes that
            # explicit rather than letting it fall out of an enforcement state
            # that means something else.
            calls.append(session.absorb(event, record, event.result,
                                        candidates=candidates,
                                        execution=EXECUTED))
        return {"session": trace.session, "data_source": trace.data_source,
                "origin": trace.origin, "note": trace.note, "mode": self.mode,
                # A replay forwards nothing to any server, so nothing was
                # attempted. `enforced: False` used to stand here as a literal;
                # it said less than this does, because it could not tell "we did
                # not try" from "we tried and it did nothing".
                "enforcement_state": NOT_ATTEMPTED, "calls": calls,
                "held_at_end": session.held,
                "capability_at_end": session.capability}

    @property
    def every_tool(self) -> list[tuple[str | None, str]]:
        """The contract's candidate set: every registered tool, at every index.

        Identities, not names. On a 227-tool union the name-keyed version of
        this property answered 219, so eight tools were absent from the
        candidate space entirely -- not UNKNOWN in it, absent from it.
        """
        return sorted(self.profiles, key=lambda k: (str(k[0]), k[1]))
