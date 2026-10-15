"""Where the PUBLIC ARSF Evaluation Core is, and the proof that it is that one.

THIS MODULE DEFINES NO SECURITY SEMANTICS. It finds a directory and puts it on
`sys.path`. Everything that decides anything is in the Core.

WHY A SEPARATE RESOLVER FROM `common.resolve_arsf`. They look for different
trees and must never be allowed to find each other's.

    common.resolve_arsf        the PRIVATE ARSF source. Has `core/gate/`,
                               `Session.decide()` and a Policy layer.
    resolve_evaluation_core    the PUBLIC Evaluation Core. Has
                               `core/evaluation.py`; has no Policy layer and
                               no `core/gate/`.

The canonical 01..13 layer is a consumer of the SECOND one only. A silent
fallback to the private tree would make every canonical artifact a lie about
which code produced it, so the two markers below are checked in both
directions: the public one must be present AND the private one must be absent.
A tree that has both is refused rather than preferred, because a tree that has
both is not a tree this layer knows how to describe.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

#: `<root>/core/evaluation.py` is the public entry point and exists nowhere
#: else: the private tree reaches the same ARSF functions through
#: `Session.decide()` and has no such file.
PUBLIC_MARKER = Path("core") / "evaluation.py"

#: `<root>/core/gate/` is the legacy CLI gate. It is private-only, and the
#: canonical layer must never import from a tree that has it.
PRIVATE_MARKER = Path("core") / "gate"

#: The environment variable a caller uses to say exactly which checkout to run
#: against. First in the order so that a development run can be pointed at a
#: working copy without editing a file.
ENV_VAR = "ARSF_EVALUATION_CORE"

#: Set by `put_core_on_path` when asked, so that importing a checkout leaves no
#: `__pycache__` behind in it. A protected distribution tree must stay
#: byte-for-byte what it was.
NO_BYTECODE_ENV = "ARSF_NO_BYTECODE"


class EvaluationCoreNotFound(FileNotFoundError):
    """No directory in the search order holds a public Evaluation Core."""


class NotAPublicEvaluationCore(RuntimeError):
    """A directory was named, and what is there is not the public Core."""


def _here() -> Path:
    return Path(__file__).resolve()


def search_order(configured: str | None = None) -> list[tuple[str, Path]]:
    """Every place a public Core is looked for, in order, with why.

    Returned rather than walked so that a failure can report what it tried and
    a test can assert the order without reading an exception message.
    """
    src = _here().parent          # .../<overlay>/src
    overlay = src.parent          # .../<overlay>
    order: list[tuple[str, Path | None]] = [
        (f"{ENV_VAR} environment variable", os.environ.get(ENV_VAR)),
        ("evaluation_core.root in the canonical config", configured),
        # The DISTRIBUTION layout: this overlay sits inside the Core checkout
        # as `<core-root>/arsf_middle_report/`, so the Core is two up.
        ("the checkout this overlay is installed in", overlay.parent),
        ("a sibling named arsf-evaluation-core", overlay.parent / "arsf-evaluation-core"),
        ("a sibling integration working copy",
         overlay.parent / "_arsf_middle_report_integration_test"),
    ]
    return [(why, Path(value)) for why, value in order if value]


def verify(root: Path) -> Path:
    """`root` holds the public Core, or say which half of the test it failed."""
    root = Path(root)
    if not (root / PUBLIC_MARKER).is_file():
        raise NotAPublicEvaluationCore(
            f"{root} is not a public ARSF Evaluation Core: {PUBLIC_MARKER} is "
            f"not there. The canonical 01..13 layer runs against the public "
            f"Core only -- the private ARSF tree reaches the same functions "
            f"through Session.decide(), which this layer does not call.")
    if (root / PRIVATE_MARKER).is_dir():
        raise NotAPublicEvaluationCore(
            f"{root} holds {PRIVATE_MARKER}, which belongs to the PRIVATE ARSF "
            f"tree. The canonical layer refuses a tree that carries the legacy "
            f"gate rather than preferring one marker over the other: a tree "
            f"with both is not one this layer can honestly describe.")
    return root.resolve()


def resolve_evaluation_core(configured: str | None = None) -> Path:
    """The first entry in `search_order` that verifies. Never a silent guess.

    A directory that EXISTS but fails `verify` is reported with its reason
    rather than skipped, because "I looked there and it was the wrong tree" and
    "I never looked there" are different answers and a reader who cannot tell
    them apart will fix the wrong thing.
    """
    tried: list[str] = []
    for why, candidate in search_order(configured):
        if not candidate.is_dir():
            tried.append(f"{candidate} ({why}): no such directory")
            continue
        try:
            return verify(candidate)
        except NotAPublicEvaluationCore as exc:
            tried.append(f"{candidate} ({why}): {exc.args[0].split(': ', 1)[-1]}")
    raise EvaluationCoreNotFound(
        "no public ARSF Evaluation Core found. Looked at:\n  "
        + "\n  ".join(tried)
        + f"\nSet {ENV_VAR} to a checkout that holds {PUBLIC_MARKER}.")


def put_core_on_path(root: Path, *, write_bytecode: bool | None = None) -> Path:
    """`<root>/core` at the front of `sys.path`, the way the Core's own tests do.

    `write_bytecode=False` (or `ARSF_NO_BYTECODE=1`) makes the import leave no
    `__pycache__` in the checkout. That is not a performance setting: a
    protected distribution tree has to stay byte-for-byte what it was, and an
    import is otherwise a write.
    """
    _refuse_a_second_tree(Path(root))
    if write_bytecode is None:
        write_bytecode = os.environ.get(NO_BYTECODE_ENV, "") not in ("1", "true", "TRUE")
    if not write_bytecode:
        sys.dont_write_bytecode = True
    core = str(Path(root) / "core")
    if core not in sys.path:
        sys.path.insert(0, core)
    return Path(core)


#: Modules ARSF publishes from `<root>/core/`. If one of these is already
#: imported from somewhere else, a second tree is being bound on top of the
#: first and the loser is invisible.
SHARED_MODULE_NAMES = ("arsf_paths", "profiler", "runtime", "reach",
                       "invariant", "evidence", "enforcement")


class TwoTreesBound(RuntimeError):
    """Two ARSF checkouts in one interpreter. The second would not win."""


def _refuse_a_second_tree(root: Path) -> None:
    """Raise if an ARSF module is already loaded from outside `root`.

    THE FAILURE THIS PREVENTS. The private tree and the public Core both
    publish `arsf_paths`. Python imports a module name once per process, so a
    process that has already loaded one tree's `arsf_paths` hands THAT module
    to the second tree's code -- which then reads paths, taxonomies and
    corpora belonging to a checkout it was never pointed at. It surfaced here
    as an AttributeError, which was luck: a tree that happened to answer would
    have produced a report about the wrong code with nothing to show for it.
    """
    core = (root / "core").resolve()
    for name in SHARED_MODULE_NAMES:
        module = sys.modules.get(name)
        origin = getattr(module, "__file__", None)
        if module is None or not origin:
            continue
        if core not in Path(origin).resolve().parents:
            raise TwoTreesBound(
                f"{name!r} is already imported from {origin}, which is not "
                f"under {core}. Two ARSF checkouts cannot be bound in one "
                f"interpreter: the module name is taken, so this tree's code "
                f"would silently run against the other tree's paths. Run the "
                f"two in separate processes.")


def bind(configured: str | None = None, *, write_bytecode: bool | None = None) -> Path:
    """Resolve and bind in one call. Returns the Core ROOT, not `<root>/core`."""
    root = resolve_evaluation_core(configured)
    put_core_on_path(root, write_bytecode=write_bytecode)
    return root
