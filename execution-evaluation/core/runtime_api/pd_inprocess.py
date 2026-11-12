"""The REAL Decision source: Policy Decision's DecisionService, in this process.

    ARSF_DECISION_SOURCE=pd-inprocess   (default: unconfigured -> every control FAILED)
    ARSF_PD_ROOT=<path to policy-decision>   (default: the sibling folder
                  `<guard>/policy-decision` of this repository)
    DECISION_*  -- read by Policy Decision's OWN `Settings.from_env()`
                  (DECISION_OPA_BIN, DECISION_CORE_PATH, DECISION_ENTERPRISE_PATH,
                  DECISION_OPA_TIMEOUT, DECISION_OPA_CONCURRENCY,
                  DECISION_OPA_QUEUE_WAIT ...). Nothing here re-implements,
                  overrides or defaults them.

What it does (2026-10-30)
- `decide(d1)` hands the stored D1 body, unchanged, to
  `DecisionService.decide_for_enforcement(d1)` and returns the DecisionResult
  as PD returned it (a Decision, or PD's own `{decision: None, error}`).
  No ctx, policy setting or approval is injected: PD builds its ctx itself.
  A PD error object is returned as is -- the control layer turns it into a
  FAILED control with PD's error code, never into DENY and never into ALLOW.
- ONE DecisionService per source object, created at startup, so PD's
  per-session Decision history and its same-evaluation retry cache live as
  long as the server. PD loads its Policy and checks OPA when it is created;
  if PD reports NOT_READY the server still starts (reception and evaluation
  are independent of PD), `/readyz` and `--print-config` say so, and every
  Decision request fails with DECISION_SOURCE_NOT_READY without calling PD.
- `close()` (server stop, `--print-config`, process exit; idempotent) calls
  PD's public `DecisionService.close()` (2026-11-01, PD 1bc012c), which
  deletes only the Policy data file that service wrote. EV no longer reads
  PD's private attributes or deletes PD files itself.
- Problems that make PD unusable at all (folder missing, a PD module name
  already imported from somewhere else, invalid DECISION_* numbers, PD
  raising while it is created) are CONFIGURATION errors: the server does not
  start (exit 2).

How PD's code is loaded (PD is not a package)
PD's modules import each other by top-level name (`import engine`,
`from adapter import config`, `from audit.history import ...`, `from resolver
import response`, `import opa_client`, `import service`). To load them
without changing PD, without touching `sys.path` and without depending on the
current directory, a finder that answers ONLY for those six top-level names,
and only from the PD folder, is put in front of `sys.meta_path` for the
duration of the import and removed afterwards. Before loading, any module
already imported under one of those names from a different place is a
conflict (PD_IMPORT_CONFLICT) -- nothing in `sys.modules` is deleted or
replaced. After loading, every module's file is checked to be inside the PD
folder. Bytecode writing is off during the import, so nothing is written into
the PD folder. The six names stay in `sys.modules` for the life of the
process (that is how PD's own imports find each other); no module of this
server uses those names.

Not here: the result callback, session serialisation, approvals, TRANSFORM
re-requests, the Guard loop. The control layer hands PD's DecisionResult to
EN's common entry `build_adapter_result` (2026-11-03) and serves EN's normal
result for all four Decisions (schema 1.0); no approval / revision workflow runs.
"""

from __future__ import annotations

import atexit
import copy
import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import logging
import os
import sys
import threading
import weakref
from pathlib import Path
from typing import Any, Mapping

from .control import DecisionSource, DecisionSourceError

logger = logging.getLogger("arsf.runtime_api")

ENV_DECISION_SOURCE = "ARSF_DECISION_SOURCE"
ENV_PD_ROOT = "ARSF_PD_ROOT"
SOURCE_UNCONFIGURED, SOURCE_PD_INPROCESS = "unconfigured", "pd-inprocess"
#: 2026-11-01: PD's decide_and_enforce() (EN inside PD) -- built by
#: control.control_from_environment() with pd_enforce.PDEnforcementBoundary.
SOURCE_PD_INPROCESS_ENFORCE = "pd-inprocess-enforce"
DECISION_SOURCES = (SOURCE_UNCONFIGURED, SOURCE_PD_INPROCESS, SOURCE_PD_INPROCESS_ENFORCE)

#: `<guard>/policy-decision`, the sibling of this repository (repository
#: layout, not a personal path). Override with ARSF_PD_ROOT.
DEFAULT_PD_ROOT = Path(__file__).resolve().parents[3] / "policy-decision"

#: PD's top-level import names. Only these are ever served by the PD finder.
PD_TOP_LEVEL = ("engine", "opa_client", "opa_http", "service", "adapter", "audit", "resolver")
#: Modules PD's service imports (directly or not); each must come from PD_ROOT.
PD_MODULES = ("service", "engine", "opa_client", "adapter", "adapter.config",
              "adapter.digest", "adapter.pei", "audit", "audit.history",
              "resolver", "resolver.response", "resolver.resolve")

_LOAD_LOCK = threading.Lock()


class PDLoadError(ValueError):
    """PD could not be loaded or created. A ValueError so that `__main__`
    reports it as a configuration error (exit 2) before any socket opens."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


# --------------------------------------------------------------------- loading

def _inside(path: str | os.PathLike | None, root: Path) -> bool:
    if not path:
        return False
    try:
        Path(path).resolve().relative_to(root)
    except ValueError:
        return False
    return True


def _origin(module) -> str | None:
    """A module's file; for a package without `__file__`, None."""
    return getattr(module, "__file__", None)


class _PDFinder(importlib.abc.MetaPathFinder):
    """Serves PD's top-level names (`names`, default the six of PD_TOP_LEVEL)
    from PD_ROOT only -- never from sys.path, never from the current
    directory. Anything else: not mine."""

    def __init__(self, root: Path, names: tuple[str, ...] = PD_TOP_LEVEL):
        self.root = root
        self.names = names

    def find_spec(self, fullname, path=None, target=None):
        parts = fullname.split(".")
        if parts[0] not in self.names:
            return None
        base = self.root.joinpath(*parts)
        package_init = base / "__init__.py"
        if package_init.is_file():
            return importlib.util.spec_from_file_location(
                fullname, package_init, submodule_search_locations=[str(base)])
        module_file = base.with_suffix(".py")
        if module_file.is_file():
            return importlib.util.spec_from_file_location(fullname, module_file)
        # A PD name that PD does not have: refuse rather than fall through
        # to whatever else is importable under that name.
        raise ModuleNotFoundError(f"{fullname} is not part of Policy Decision", name=fullname)


class PDModules:
    """The loaded PD modules and where each came from (for diagnostics)."""

    def __init__(self, root: Path):
        self.root = root
        self.service = sys.modules["service"]
        self.opa_client = sys.modules["opa_client"]
        self.origins = {name: _origin(sys.modules[name]) for name in PD_MODULES}

    def describe(self) -> dict:
        return {name: Path(origin).resolve().relative_to(self.root).as_posix()
                for name, origin in self.origins.items()}


def resolve_pd_root(value: str | os.PathLike | None = None,
                    environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    raw = value if value is not None else ((env.get(ENV_PD_ROOT) or "").strip() or None)
    root = Path(raw) if raw is not None else DEFAULT_PD_ROOT
    root = root.expanduser().resolve()
    if not (root / "service.py").is_file() or not (root / "engine.py").is_file():
        raise PDLoadError("PD_ROOT_INVALID",
                          f"{ENV_PD_ROOT} does not point at a Policy Decision folder "
                          "(service.py and engine.py expected)")
    return root


def load_pd(root: Path) -> PDModules:
    """Import PD's service from `root` (see the module doc). Idempotent for
    the same root; refuses a second, different root in the same process."""
    with _LOAD_LOCK:
        loaded = {name: module for name, module in list(sys.modules.items())
                  if name.split(".")[0] in PD_TOP_LEVEL}
        foreign = sorted(name for name, module in loaded.items()
                         if not _inside(_origin(module), root))
        if foreign:
            raise PDLoadError(
                "PD_IMPORT_CONFLICT",
                "module name(s) Policy Decision needs are already imported from "
                f"elsewhere in this process: {', '.join(foreign)}")
        if all(name in sys.modules for name in PD_MODULES):
            return _verified(root)
        finder = _PDFinder(root)
        saved = sys.dont_write_bytecode
        sys.dont_write_bytecode = True     # never leave __pycache__ in PD's folder
        sys.meta_path.insert(0, finder)
        try:
            importlib.import_module("service")
        except PDLoadError:
            raise
        except Exception as exc:  # noqa: BLE001 -- any import failure is a config error
            raise PDLoadError("PD_IMPORT_FAILED",
                              f"importing Policy Decision failed ({type(exc).__name__})") from exc
        finally:
            try:
                sys.meta_path.remove(finder)
            except ValueError:  # pragma: no cover
                pass
            sys.dont_write_bytecode = saved
        return _verified(root)


def _verified(root: Path) -> PDModules:
    missing = [name for name in PD_MODULES if name not in sys.modules]
    wrong = [name for name in PD_MODULES
             if name in sys.modules and not _inside(_origin(sys.modules[name]), root)]
    if missing or wrong:
        raise PDLoadError("PD_IMPORT_CONFLICT",
                          f"Policy Decision modules not loaded from {ENV_PD_ROOT}: "
                          f"{', '.join(missing + wrong)}")
    service = sys.modules["service"]
    for attr in ("DecisionService", "Settings"):
        if not hasattr(service, attr):
            raise PDLoadError("PD_ENTRY_POINT_MISSING", f"service.{attr} not found")
    for name in ("decide_for_enforcement", "close"):
        if not callable(getattr(service.DecisionService, name, None)):
            raise PDLoadError("PD_ENTRY_POINT_MISSING", f"DecisionService.{name} not found")
    return PDModules(root)


# ------------------------------------------- PD `enforce` + EN (2026-11-01, stage 4;
#                                             common EN entry since PD 508bc62, 2026-11-03)
#
# PD's `DecisionService.decide_and_enforce()` imports PD's `enforce` module on
# first use. Since PD 1bc012c `enforce.py` loads EN itself, BY FILE PATH
# (`EN_PATH = realpath(enforce.py).parents[1]/enforcement/ctrlai_enforcement.py`)
# under the name `ctrlai_enforcement`, refuses an already loaded module of that
# name from another file (ImportError), and no longer touches `sys.path`. Since
# PD 508bc62 (main 907ac36) `enforce.decide_and_enforce()` sends EVERY Decision
# to EN's common entry `build_adapter_result()`; EN picks its own per-Decision
# builder. `enforce` exposes `_en` (the EN module), `PDDecisionError` and
# `DecisionUnavailable`; the earlier `build_allow_deny_result` alias and
# `BUILDERS` map are gone and are no longer required.
#
# Division of work:
#   PD   loads EN from its file and refuses another loaded copy (enforce._load_en),
#        and calls EN's build_adapter_result (EN chooses the Decision builder).
#   EV   (here) decides WHEN that happens (once, before serving, never lazily in a
#        request), WHERE `enforce` comes from (PD finder: PD folder only, bytecode
#        off, finder removed on success and failure), that the EN file PD uses is
#        the one EV is configured with (ARSF_ENFORCEMENT_PATH or the sibling
#        default; real paths; different -> PD_EN_PATH_MISMATCH), that no other
#        `enforce` / `ctrlai_enforcement` is already loaded (refused before the
#        import, nothing deleted or replaced), and verifies the result BY
#        IDENTITY against the current PD structure (below). EV never calls EN in
#        this mode and never picks an EN builder; it records whether the import
#        changed sys.path at all.
#
# Single-threaded start-up condition: call this before serving (the boundary
# does it in its constructor). `_LOAD_LOCK` serialises this loader only.

PD_ENFORCE_MODULE = "enforce"
EN_MODULE = "ctrlai_enforcement"
#: EN's common entry that PD's `enforce.decide_and_enforce()` must call (PD 508bc62).
EN_COMMON_ENTRY = "build_adapter_result"


def _real(path: str | os.PathLike | None) -> Path | None:
    return Path(path).resolve() if path else None


def pd_expected_enforcement(root: Path) -> Path:
    """The EN file PD's enforce.py loads (its own relative rule, EN_PATH)."""
    return (root / "enforce.py").resolve().parents[1] / "enforcement" / "ctrlai_enforcement.py"


class PDEnforceModules:
    """PD's `enforce` and the EN module it is bound to, verified (see above)."""

    def __init__(self, root: Path, enforce, en, sys_path_changed: bool):
        self.root, self.enforce, self.en = root, enforce, en
        self.enforce_file = _real(_origin(enforce))
        self.en_file = _real(_origin(en))
        self.sys_path_changed_by_import = bool(sys_path_changed)

    def common_entry(self):
        """EN's `build_adapter_result` (the function PD's enforce calls for every Decision)."""
        return getattr(self.en, EN_COMMON_ENTRY, None)

    def common_entry_file(self) -> str | None:
        fn = self.common_entry()
        code = getattr(fn, "__code__", None)
        return str(_real(code.co_filename)) if code is not None else None

    @property
    def decision_unavailable(self):
        """The REAL `enforce.DecisionUnavailable` class (type identity, not a name)."""
        return self.enforce.DecisionUnavailable

    def bindings_intact(self) -> bool:
        """Still the verified objects? (cheap identity check before/after a call)"""
        try:
            return (sys.modules.get(PD_ENFORCE_MODULE) is self.enforce
                    and sys.modules.get(EN_MODULE) is self.en
                    and getattr(self.enforce, "_en", None) is self.en
                    and _wiring_problem(self.enforce, self.en) is None)
        except Exception:  # noqa: BLE001 -- anything odd is "not intact"
            return False

    def describe(self) -> dict:
        """Local diagnostics (full local paths: for --check / logs, not for HTTP)."""
        return {"pd_root": str(self.root), "enforce_file": str(self.enforce_file),
                "en_file": str(self.en_file),
                "en_common_entry": {"name": EN_COMMON_ENTRY, "file": self.common_entry_file()},
                "sys_path_changed_by_enforce_import": self.sys_path_changed_by_import}


def _wiring_problem(enforce, en) -> str | None:
    """None if `enforce` is wired to `en` exactly as EV requires, else why not.

    Required (PD 508bc62): EN's `build_adapter_result` is a callable defined in
    the expected EN file; PD's public `enforce.decide_and_enforce` refers to it
    (the name is in its code -- how EN then picks its own per-Decision builder is
    EN's business, not re-decided here); if `enforce` also binds that name it is
    EN's very function; `PDDecisionError` is EN's class and `DecisionUnavailable`
    is PD's subclass of it. The removed `build_allow_deny_result` alias and
    `BUILDERS` map are not required."""
    entry = getattr(en, EN_COMMON_ENTRY, None)
    code = getattr(entry, "__code__", None)
    if not (callable(entry) and getattr(entry, "__module__", None) == EN_MODULE
            and code is not None and _real(code.co_filename) == _real(_origin(en))):
        return f"EN's {EN_COMMON_ENTRY} is missing or not defined in the expected EN file"
    if hasattr(enforce, EN_COMMON_ENTRY) and getattr(enforce, EN_COMMON_ENTRY) is not entry:
        return f"enforce.{EN_COMMON_ENTRY} is not EN's function"
    entry_point = getattr(enforce, "decide_and_enforce", None)
    names = getattr(getattr(entry_point, "__code__", None), "co_names", ())
    if EN_COMMON_ENTRY not in names:
        return (f"enforce.decide_and_enforce does not call EN's {EN_COMMON_ENTRY} "
                "(PD older than the common-entry contract)")
    if getattr(enforce, "PDDecisionError", None) is not getattr(en, "PDDecisionError", object()):
        return "enforce.PDDecisionError is not EN's"
    du = getattr(enforce, "DecisionUnavailable", None)
    if not (isinstance(du, type) and issubclass(du, en.PDDecisionError)
            and du.__module__ == PD_ENFORCE_MODULE):
        return "enforce.DecisionUnavailable is missing or not an EN PDDecisionError"
    return None


def _verify_enforce(root: Path, expected_en: Path, enforce, en, service) -> None:
    if _real(_origin(enforce)) != (root / "enforce.py").resolve():
        raise PDLoadError("PD_ENFORCE_CONFLICT", "module 'enforce' is not PD's enforce.py")
    if _real(_origin(en)) != expected_en or sys.modules.get(EN_MODULE) is not en:
        raise PDLoadError("PD_EN_CONFLICT", "module 'ctrlai_enforcement' is not the expected EN file")
    if getattr(enforce, "_en", None) is not en or _real(getattr(enforce, "EN_PATH", None)) != expected_en:
        raise PDLoadError("PD_ENFORCE_CONTRACT_UNSUPPORTED",
                          "enforce does not load EN from the expected file (_en / EN_PATH)")
    problem = _wiring_problem(enforce, en)
    if problem is not None:
        raise PDLoadError("PD_ENFORCE_BINDING_MISMATCH", problem)
    if getattr(enforce, "DecisionService", None) is not service.DecisionService:
        raise PDLoadError("PD_ENFORCE_BINDING_MISMATCH",
                          "enforce.DecisionService is not PD service.DecisionService")
    for owner, name in ((enforce, "decide_and_enforce"),
                        (service.DecisionService, "decide_and_enforce"),
                        (service.DecisionService, "close")):
        if not callable(getattr(owner, name, None)):
            raise PDLoadError("PD_ENTRY_POINT_MISSING", f"{name} not found")


def load_pd_enforce(root: Path, enforcement_path: str | os.PathLike | None = None,
                    environ: Mapping[str, str] | None = None) -> PDEnforceModules:
    """Load and verify PD's `enforce` (which loads EN). Requires load_pd(root)
    first. Raises PDLoadError; never deletes or replaces a module."""
    from .control import ENV_ENFORCEMENT_PATH, _DEFAULT_ENFORCEMENT
    env = os.environ if environ is None else environ
    pd = load_pd(root)                                    # PD's own modules first (verified)
    enforce_file = root / "enforce.py"
    if not enforce_file.is_file():
        raise PDLoadError("PD_ENFORCE_MISSING", "Policy Decision has no enforce.py")
    expected_en = pd_expected_enforcement(root)
    configured = Path(enforcement_path or (env.get(ENV_ENFORCEMENT_PATH) or "").strip()
                      or _DEFAULT_ENFORCEMENT)
    if not expected_en.is_file():
        raise PDLoadError("PD_EN_MISSING", "the Enforcement file Policy Decision loads is missing")
    if not configured.is_file() or configured.resolve() != expected_en:
        raise PDLoadError("PD_EN_PATH_MISMATCH",
                          f"{ENV_ENFORCEMENT_PATH} is not the Enforcement file Policy Decision "
                          "loads (<PD root>/../enforcement/ctrlai_enforcement.py)")
    with _LOAD_LOCK:
        present = sys.modules.get(PD_ENFORCE_MODULE)
        if present is not None and _real(_origin(present)) != enforce_file.resolve():
            raise PDLoadError("PD_ENFORCE_CONFLICT",
                              "a module named 'enforce' from elsewhere is already loaded")
        loaded_en = sys.modules.get(EN_MODULE)
        if loaded_en is not None and _real(_origin(loaded_en)) != expected_en:
            raise PDLoadError("PD_EN_CONFLICT",
                              "a module named 'ctrlai_enforcement' from another file is already loaded")
        if present is not None:                           # already loaded: verify, reuse
            _verify_enforce(root, expected_en, present, sys.modules.get(EN_MODULE), pd.service)
            return PDEnforceModules(root, present, present._en, False)
        path_before = list(sys.path)
        finder = _PDFinder(root, PD_TOP_LEVEL + (PD_ENFORCE_MODULE,))
        saved = sys.dont_write_bytecode
        sys.dont_write_bytecode = True                    # PD's EN exec too: no bytecode
        sys.meta_path.insert(0, finder)
        try:
            module = importlib.import_module(PD_ENFORCE_MODULE)
        except ImportError as exc:
            # PD's own refusal of another EN copy is an ImportError as well
            raise PDLoadError("PD_ENFORCE_IMPORT_FAILED",
                              f"importing PD enforce failed ({type(exc).__name__})") from exc
        except Exception as exc:  # noqa: BLE001
            raise PDLoadError("PD_ENFORCE_IMPORT_FAILED",
                              f"importing PD enforce failed ({type(exc).__name__})") from exc
        finally:
            try:
                sys.meta_path.remove(finder)
            except ValueError:  # pragma: no cover
                pass
            sys.dont_write_bytecode = saved
        changed = sys.path != path_before
        if changed:
            logger.warning("pd-inprocess: importing PD enforce changed sys.path (left as is)")
        _verify_enforce(root, expected_en, module, sys.modules.get(EN_MODULE), pd.service)
        logger.info("pd-inprocess: loaded PD enforce (EN loaded by PD from its file)")
        return PDEnforceModules(root, module, module._en, changed)


def shadowed_elsewhere(root: Path) -> dict[str, str]:
    """PD names that ALSO exist on sys.path outside PD (diagnostic only):
    after PD is loaded those modules cannot be imported by this process."""
    found = {}
    for name in PD_TOP_LEVEL:
        try:
            spec = importlib.machinery.PathFinder.find_spec(name)
        except (ImportError, ValueError):  # pragma: no cover
            spec = None
        if spec is None:
            continue
        where = spec.origin if spec.origin not in (None, "namespace") else \
            ",".join(spec.submodule_search_locations or [])
        if not _inside(spec.origin, root):
            found[name] = where
    return found


# ----------------------------------------------------------------- the source

class PDInProcessDecisionSource(DecisionSource):
    """One PD DecisionService for the life of the server (see module doc)."""

    name = SOURCE_PD_INPROCESS
    configured = True

    def __init__(self, *, pd_root: str | os.PathLike | None = None,
                 environ: Mapping[str, str] | None = None):
        self.root = resolve_pd_root(pd_root, environ)
        self.modules = load_pd(self.root)
        service_mod = self.modules.service
        try:
            # PD's own settings convention and precedence (process environment).
            self.settings = service_mod.Settings.from_env()
        except (TypeError, ValueError) as exc:
            raise PDLoadError("PD_SETTINGS_INVALID",
                              f"a DECISION_* setting is not valid ({type(exc).__name__})") from None
        try:
            self.service = service_mod.DecisionService(self.settings)
        except Exception as exc:  # noqa: BLE001
            raise PDLoadError("PD_INIT_FAILED",
                              f"creating DecisionService raised {type(exc).__name__}") from None
        self._closed = False
        ready, body = self.service.readiness()
        self.ready = bool(ready)
        self.readiness = body                      # status, policy_version, checks
        try:
            self.opa_version = self.modules.opa_client.version(
                getattr(self.settings, "opa_target", self.settings.opa_bin))
        except Exception:  # noqa: BLE001 -- diagnostic only; readiness already says it
            self.opa_version = None
        self.calls = 0
        worst = self.settings.opa_queue_wait + self.settings.opa_timeout
        self.worst_case_seconds = worst
        # PD's own close() removes the combined Policy data file this service wrote
        # (PD >= 1bc012c); called on server stop / --print-config / process exit.
        atexit.register(_close_ref, weakref.ref(self))
        level = logging.INFO if self.ready else logging.WARNING
        logger.log(level, "decision source pd-inprocess: %s (policy %s, opa %s, checks %s)",
                   body.get("status"), body.get("policy_version"),
                   self.opa_version or "unavailable",
                   ",".join(f"{k}={v}" for k, v in sorted(body.get("checks", {}).items())))

    def describe(self) -> dict:
        return {"mode": self.name, "pd_root": str(self.root),
                "status": "READY" if self.ready else "NOT_READY",
                "policy_version": self.readiness.get("policy_version"),
                "checks": dict(self.readiness.get("checks") or {}),
                "opa_bin": self.settings.opa_bin, "opa_version": self.opa_version,
                "core_path": str(self.settings.core_path),
                "enterprise_path": None if self.settings.enterprise_path is None
                else str(self.settings.enterprise_path),
                "opa_timeout_seconds": self.settings.opa_timeout,
                "opa_queue_wait_seconds": self.settings.opa_queue_wait,
                "opa_concurrency": self.settings.opa_concurrency}

    def decide(self, d1: Mapping[str, Any]) -> Mapping[str, Any]:
        if self._closed:
            raise DecisionSourceError("DECISION_SOURCE_CLOSED", "the PD source was closed")
        if not self.ready:
            # Initialisation failure (OPA / Policy not loadable at start):
            # distinct from an evaluation failure, and PD is not called.
            raise DecisionSourceError("DECISION_SOURCE_NOT_READY",
                                      "Policy Decision was not ready at start")
        snapshot = copy.deepcopy(dict(d1))
        body = copy.deepcopy(snapshot)             # PD gets its own copy
        self.calls += 1
        try:
            result = self.service.decide_for_enforcement(body)
        except Exception as exc:  # noqa: BLE001 -- PD raising is not a Decision
            logger.error("pd-inprocess: decide_for_enforcement raised %s for evaluation %s",
                         type(exc).__name__, _evaluation_id(snapshot))
            raise DecisionSourceError("DECISION_ENGINE_ERROR",
                                      "Policy Decision raised while deciding") from None
        if body != snapshot or dict(d1) != snapshot:
            logger.error("pd-inprocess: the D1 was modified during the Decision "
                         "(evaluation %s)", _evaluation_id(snapshot))
            raise DecisionSourceError("DECISION_INPUT_MUTATED",
                                      "the D1 changed while Policy Decision evaluated it")
        if isinstance(result, Mapping):
            error = result.get("error") if isinstance(result.get("error"), Mapping) else {}
            logger.info("pd-inprocess: evaluation %s -> %s decision_id=%s policy=%s "
                        "reason=%s rules=%s%s",
                        _evaluation_id(snapshot), result.get("decision"),
                        result.get("decision_id"), result.get("policy_version"),
                        result.get("reason_code"), _rule_ids(result),
                        f" error={error.get('code')}" if error else "")
        return result

    def close(self) -> None:
        """Idempotent. Marks this source closed (no further Decision requests) and
        calls PD's public `DecisionService.close()` once, which deletes only the
        Policy data file THIS service wrote (other services' files stay). It does
        not wait for or interrupt an evaluation already running inside PD: that
        call either finishes with the data OPA already read or -- if the file is
        gone before OPA reads it -- fails with PD's DECISION_SERVICE_UNAVAILABLE
        (retryable). It never becomes a Decision without the Policy."""
        if self._closed:
            return
        self._closed = True
        try:
            self.service.close()
        except Exception as exc:  # noqa: BLE001 -- closing must not raise at shutdown
            logger.warning("pd-inprocess: DecisionService.close() raised %s", type(exc).__name__)


def _close_ref(ref) -> None:
    source = ref()
    if source is not None:
        source.close()


def _evaluation_id(d1: Mapping[str, Any]) -> Any:
    pei = d1.get("policy_evaluation_input")
    return pei.get("evaluation_id") if isinstance(pei, Mapping) else None


def _rule_ids(result: Mapping[str, Any]) -> list:
    """Matched rule ids only (PD's `matched_rule_ids`; no values) for the log line."""
    ids = result.get("matched_rule_ids")
    return [str(i) for i in ids] if isinstance(ids, list) else []


# ------------------------------------------------------------- configuration

def decision_source_mode(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    mode = (env.get(ENV_DECISION_SOURCE) or "").strip().lower() or SOURCE_UNCONFIGURED
    if mode not in DECISION_SOURCES:
        raise ValueError(f"{ENV_DECISION_SOURCE} must be one of "
                         f"{', '.join(DECISION_SOURCES)} (the synthetic source is test-only "
                         "and cannot be selected)")
    return mode


def decision_source_from_environment(environ: Mapping[str, str] | None = None) -> DecisionSource | None:
    """None for `unconfigured` (the coordinator's fail-closed default); the
    real PD source for `pd-inprocess`. Raises ValueError (config error).
    `pd-inprocess-enforce` is not a DecisionSource (it yields EN results):
    use control.control_from_environment()."""
    mode = decision_source_mode(environ)
    if mode == SOURCE_PD_INPROCESS_ENFORCE:
        raise ValueError(f"{ENV_DECISION_SOURCE}={SOURCE_PD_INPROCESS_ENFORCE} is an EN-result "
                         "supply, built by control_from_environment(), not a DecisionSource")
    if mode == SOURCE_PD_INPROCESS:
        return PDInProcessDecisionSource(environ=environ)
    return None
