"""ARSF middle-report generators. CONSUMERS of ARSF, never a second one.

TWO FAMILIES, TWO TREES, ONE RULE. Both drive ARSF and neither reimplements
it, but they are pointed at different checkouts and only one of them is
deployed.

LEGACY -- the private ARSF tree, through `Session.decide()`:

    common.py       paths, atomic writes, and the UNKNOWN / ERROR distinction
    collector.py    calls ARSF and keeps what it returns
    comparison.py   two trajectories, side by side, ungraded
    formatter.py    the Markdown half -- fewer values, never different ones
    exporter.py     the legacy 17 fixed filenames, atomic replace, the manifest

CANONICAL 01..13 -- the PUBLIC ARSF Evaluation Core, through the two-method
pre/post boundary. This family never calls `Session.decide()`, never imports
`gate.authorization_source`, and never imports `common.py`:

    core_source.py                 finds the PUBLIC Core and refuses any other
    decision_boundary.py           no Decision value reaches a canonical artifact
    canonical_io.py                filenames, atomic writes, the semantic notes
    evaluation_core_collector.py   one run of each trajectory, both halves kept
    artifact_views.py              01..13, projections of that one run
    canonical_formatter.py         the human-readable half
    canonical_exporter.py          output/canonical/, fixed filenames
    canonical_cli.py               one argparse, thirteen thin wrappers

WHICH SHIPS. Only the canonical family is deployed into the public Evaluation
Core checkout. The legacy family resolves the private tree and could not run
there; it stays in the development workspace with its own suite.

Nothing in this package classifies, observes, relates, carries, projects,
evaluates an invariant or decides. Every one of those is a call into ARSF, and
where ARSF does not expose a value these modules record the absence rather
than deriving one.
"""
