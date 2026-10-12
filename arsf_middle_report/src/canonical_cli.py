"""One argparse, one run, thirteen thin wrappers. No logic is copied.

`--help` IS FREE OF SIDE EFFECTS, and that is structural rather than careful:
`parse_args()` returns (or exits on `--help`) BEFORE `collect()` is reached, so
there is no path on which asking for help evaluates a trajectory or writes a
file. The legacy entry point could not say that -- it had no argument parser at
all, so `--help` was ignored and ran a full generation.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .canonical_io import ARTIFACT_FILENAMES, ARTIFACT_TITLES, CANONICAL_DIR
from .canonical_exporter import export
from .canonical_formatter import render
from .evaluation_core_collector import collect, load_config

#: Artifacts whose shape is per-call, so `--call` means something.
PER_CALL = (3, 4, 12)

#: Artifacts that are organised BY SCENARIO, so `--scenario` means something.
#: 01 is a static profile of the catalogue and 11 is a comparison of PAIRS of
#: trajectories; neither has a scenario to narrow to. A filter that silently
#: does nothing is worse than one that is refused -- the first version of this
#: CLI accepted `--scenario no-such-thing` on artifact 01 and printed a full
#: report, which a reader would have taken for a filtered one.
PER_SCENARIO = (2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 13)


def build_parser(number: int) -> argparse.ArgumentParser:
    name = ARTIFACT_FILENAMES[number].replace(".json", ".py")
    p = argparse.ArgumentParser(
        prog=name,
        description="ARSF canonical artifact %02d -- %s. Runs against the "
                    "PUBLIC ARSF Evaluation Core only: Session.decide() is "
                    "never called and gate.authorization_source is never "
                    "imported."
                    % (number, ARTIFACT_TITLES[number]),
        epilog="Printing this help evaluates nothing and writes nothing.")
    p.add_argument("--scenario", metavar="ID",
                   help="only this scenario (default: every scenario)")
    if number in PER_CALL:
        p.add_argument("--call", metavar="N", type=int,
                       help="only this call index within the scenario")
    p.add_argument("--format", choices=("text", "json"), default="text",
                   help="human-readable (default) or the canonical JSON")
    p.add_argument("--output", metavar="PATH", type=Path,
                   help="write to PATH instead of stdout")
    p.add_argument("--write-json", action="store_true",
                   help="also write the canonical JSON to %s/%s"
                        % (CANONICAL_DIR.name, ARTIFACT_FILENAMES[number]))
    p.add_argument("--list-scenarios", action="store_true",
                   help="name the scenarios this artifact can be built for, "
                        "read from the config file without running anything")
    p.add_argument("--core", metavar="PATH",
                   help="the public Evaluation Core checkout to run against "
                        "(overrides ARSF_EVALUATION_CORE and the config)")
    return p


def main(number: int, argv: list[str] | None = None) -> int:
    args = build_parser(number).parse_args(argv)
    # Nothing above this line has evaluated anything or touched the disk.

    config = load_config()
    if args.core:
        config = dict(config, evaluation_core={"root": args.core})

    if args.list_scenarios:
        for s in config.get("scenarios", []):
            print("%-26s %s" % (s["scenario_id"], s.get("title", "")))
        return 0

    known = [s["scenario_id"] for s in config.get("scenarios", [])]
    if args.scenario is not None:
        if number not in PER_SCENARIO:
            parser = build_parser(number)
            parser.error(
                "--scenario does not apply to artifact %02d: it is not "
                "organised by scenario. Refusing rather than ignoring the "
                "filter and printing an unfiltered report." % number)
        if args.scenario not in known:
            build_parser(number).error(
                "no scenario %r. This config defines: %s"
                % (args.scenario, ", ".join(known)))
    if getattr(args, "call", None) is not None and args.scenario is None:
        build_parser(number).error(
            "--call needs --scenario: call 2 of which trajectory?")

    from . import artifact_views
    run = collect(config)
    kwargs = {"scenario": args.scenario}
    if number in PER_CALL:
        kwargs["call"] = getattr(args, "call", None)
    data = artifact_views.build(number, run, **kwargs)

    text = (json.dumps(data, indent=1, ensure_ascii=False) + "\n"
            if args.format == "json" else render(number, data))
    if args.write_json:
        export(number, data)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
        print("wrote %s" % args.output)
    else:
        sys.stdout.write(text)
    return 0
