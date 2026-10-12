#!/usr/bin/env python3
"""Every canonical artifact, from ONE evaluation run, into `output/canonical/`.

NOT A FOURTEENTH IMPLEMENTATION. This script calls the same
`evaluation_core_collector.collect()` the thirteen wrappers call, and the same
`artifact_views.artifact_NN` projections. It exists so that a reader who wants
all thirteen does not pay for thirteen catalogue classifications.

    python generate_canonical_report.py           write all 13 JSON + Markdown
    python generate_canonical_report.py --help    evaluates NOTHING

Fixed filenames, overwritten in place, written atomically. The legacy 17 under
`output/` are not read, not written and not deleted.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src import artifact_views                              # noqa: E402
from src.canonical_exporter import export                   # noqa: E402
from src.canonical_formatter import render                  # noqa: E402
from src.canonical_io import (ARTIFACT_FILENAMES, ARTIFACT_TITLES,  # noqa: E402
                              CANONICAL_DIR, SEMANTIC_NOTES, write_atomic)
from src.evaluation_core_collector import collect, load_config   # noqa: E402


def markdown(summary: dict, run) -> str:
    """Artifact 13 as Markdown. Same values, no new ones."""
    p = summary["produced_by"]
    lines = [
        "# ARSF Middle Report -- Canonical Summary",
        "",
        "Produced by the **public ARSF Evaluation Core**. "
        "`Session.decide()` is never called and `gate.authorization_source` is "
        "never imported; this report stops at `PolicyEvaluationInput`.",
        "",
        "| | |",
        "|---|---|",
        "| core root | `%s` |" % p["core_root"],
        "| server | %s |" % p["server"],
        "| mode | %s |" % p["mode"],
        "| catalogue | %s tools |" % p["catalogue_size"],
        "| pre-execution | `%s` |" % p["api"]["pre_execution"],
        "| post-execution | `%s` |" % p["api"]["post_execution"],
        "| not called | %s |" % ", ".join("`%s`" % n for n in p["api"]["not_called"]),
        "",
        "## C_base (SUPPLIED)",
        "",
        "```json",
        __import__("json").dumps(summary["c_base"]["capability"],
                                 ensure_ascii=False, indent=1),
        "```",
        "",
        "`tools: %s` -- an unconstrained allowlist, written deliberately. "
        "C_base is never derived from a server, a catalogue or a runtime state."
        % summary["c_base"]["tools"],
        "",
    ]
    for s in summary["scenarios"]:
        ev = s["state_evolution"]
        lines += [
            "## %s" % s["scenario_id"],
            "",
            "**%s**  _(%s)_" % (s["title"], s["role"]),
            "",
            s["purpose"],
            "",
            "| call | tool | execution |",
            "|---|---|---|",
        ]
        lines += ["| %s | `%s` | %s |" % (c["order"], c["tool"], c["execution"])
                  for c in s["calls"]]
        lines += [
            "",
            "### State evolution",
            "",
            "S(0) .. S(%s), %s attempted, %s executed tool(s)."
            % (ev["final_state_index"], ev["attempted_count"],
               len(ev["executed_tools"] or [])),
            "",
            "- held identities: %s" % (", ".join("`%s`" % i for i in
                                                 (ev["held_identities"] or [])) or "_none_"),
            "- final C_current: `%s`" % ev["final_c_current"],
            "",
            "### Relationship",
            "",
            "`%s`" % s["relationship"],
            "",
            "### CARRIES  (identity level, NOT payload flow)",
            "",
        ]
        if s["carries"]:
            lines += ["- %s: %s" % (k, ", ".join("`%s`" % i for i in v))
                      for k, v in s["carries"].items()]
        else:
            lines.append("_none_")
        lines += [
            "",
            "### Security invariant",
            "",
            "| invariant | outcome |",
            "|---|---|",
        ]
        lines += ["| %s | **%s** |" % (f["id"], f["outcome"]) for f in s["invariant"]]
        lines += [
            "",
            "> %s" % s["invariant_read"],
            "",
            "### Reach",
            "",
            "Final call authorization relation: **%s**. %s"
            % (s["reach"]["authorization_of_final_call"], s["reach"]["read"]),
            "",
            "### PolicyEvaluationInput",
            "",
            "READY: **%s** -- %s evidence field(s) on the final call."
            % (s["policy_evaluation_input_ready"],
               s["policy_evaluation_input_fields"]),
            "",
        ]
    lines += ["## Semantics carried by every artifact", ""]
    lines += ["- **%s** -- %s" % (k, v) for k, v in SEMANTIC_NOTES.items()]
    lines += ["", "---", "",
              "Bel and Pl are Dempster-Shafer masses over a hypothesis frame. "
              "They are **not** risk probabilities and nothing in ARSF turns "
              "them into a single score.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="generate_canonical_report.py",
        description="Build all thirteen canonical artifacts from one run.",
        epilog="Printing this help evaluates nothing and writes nothing.")
    parser.add_argument("--scenario", metavar="ID", help="only this scenario")
    parser.add_argument("--core", metavar="PATH",
                        help="the public Evaluation Core checkout to use")
    parser.add_argument("--output-dir", metavar="DIR", type=Path,
                        default=CANONICAL_DIR)
    parser.add_argument("--no-markdown", action="store_true")
    args = parser.parse_args(argv)
    # Nothing above this line has evaluated anything or touched the disk.

    config = load_config()
    if args.core:
        config = dict(config, evaluation_core={"root": args.core})
    run = collect(config)
    print("core   %s" % run.core_root)
    print("server %s   %s tools   %s scenario(s)"
          % (run.server, run.tool_count, len(run.bundles)))

    summary = None
    for number in sorted(ARTIFACT_FILENAMES):
        kwargs = {"scenario": args.scenario} if args.scenario else {}
        data = artifact_views.build(number, run, **kwargs)
        path = export(number, data, directory=args.output_dir)
        if number == 13:
            summary = data
        print("  %02d  %-38s %s" % (number, ARTIFACT_TITLES[number], path.name))

    if not args.no_markdown and summary is not None:
        md = write_atomic(Path(args.output_dir) / "13_summary.md",
                          markdown(summary, run))
        txt = write_atomic(Path(args.output_dir) / "13_summary.txt",
                           render(13, summary))
        print("  --  %-38s %s, %s" % ("Markdown / plain-text summary",
                                      md.name, txt.name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
