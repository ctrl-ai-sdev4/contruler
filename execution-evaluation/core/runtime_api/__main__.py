"""Explicit development entry point. Importing this package opens no socket.

    python -B -m runtime_api [--config PATH] [--host H] [--port N]
        [--docs | --no-docs] [--profile-server-url URL] [--profile-timeout S]
        [--print-config]

What the server does (unchanged by any of these options): P0 reception and
validation, P1 Static Profile supply, P2 PRE evaluation (PEI), the protected
`/pei` and `/d1` reads, and the P3 result callback. Apart from the
authenticated control read (`GET .../{id}/control`, ARSF_CONTROL_AUTH_TOKEN),
which carries the Decision source's Decision and the Enforcement directive,
it never returns a decision, verdict or directive.

WHERE SETTINGS COME FROM (runtime_api/settings.py): command line >
environment (ARSF_RUNTIME_HOST, ARSF_RUNTIME_PORT, ARSF_API_DOCS,
ARSF_PROFILE_SERVER_URL, ARSF_PROFILE_TIMEOUT_SECONDS) > JSON file
(`config/runtime_api.local.json` under the project, wherever you start from,
or `--config PATH`) > defaults (127.0.0.1:8200, docs off, no Profile Server).
Tokens are NEVER in the file: ARSF_PEI_AUTH_TOKEN (read /pei, /d1) and
ARSF_RESULT_AUTH_TOKEN (POST /result) stay environment variables and must
differ. ARSF_CONTENT_EVIDENCE (1/true/yes/on, default off) turns on the
EXACT_TOKEN_RECURRENCE channel for every new session (EV request 5); like the
session limits it is environment-only, and `--print-config` shows on/off.
ARSF_DECISION_SOURCE (environment-only) selects where the control result's
Decision comes from: `unconfigured` (default: every control FAILED) or
`pd-inprocess` (the real Policy Decision service loaded from ARSF_PD_ROOT,
default `<guard>/policy-decision`; PD reads its own DECISION_* settings,
e.g. DECISION_OPA_BIN). `--print-config` shows the source and PD readiness.
ARSF_SESSION_REGISTRY_PATH (environment-only, 2026-11-05) names the
append-only session registry file that lets a restarted server refuse a
session that existed before the restart even when its caller has restarted
too (engine.py SESSION CONTINUITY); unset = DISABLED, shown by /readyz and
`--print-config` (`session_registry`), and that one case is not protected.
Malformed content stops start-up. Each generation draws a random state
epoch at start; it is logged, never configurable.

Every setting is validated BEFORE a socket is opened; a bad one exits with
status 2 and a message naming the setting, never its value. `--print-config`
validates, prints the effective settings with their sources, and exits
without serving.

Loopback by default, one process, one worker, in-memory state. Binding to
0.0.0.0 or a LAN address is allowed but is the operator's deliberate choice:
the bearer tokens are a development guard, there is no TLS, and anyone who
can reach the port can reach the unauthenticated endpoints.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import Callable, Mapping, Sequence

from .app import ENV_CONTROL_TOKEN, ENV_PEI_TOKEN, ENV_RESULT_TOKEN, create_app
from .control import control_from_environment
from .engine import content_evidence_from_environment, engine_from_environment
from .settings import ConfigError, RuntimeSettings, resolve
from .catalogue_supply import (build_supplier, reuse_margin_from_environment,
                               supply_mode_from_environment)
from .supply import ProfileSupplier

logger = logging.getLogger("arsf.runtime_api")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -B -m runtime_api",
        description="ARSF Runtime API (development server): reception, "
                    "profile supply, PRE evaluation, PEI/D1 reads and result "
                    "callback. No verdicts; nothing here permits a tool to run.")
    # Every default is None: an option the user did not give must not hide
    # the environment or the JSON file (see settings.resolve).
    parser.add_argument("--config", default=None, metavar="PATH",
                        help="settings JSON (default: config/runtime_api."
                             "local.json under the project, if present)")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", default=None)
    docs = parser.add_mutually_exclusive_group()
    docs.add_argument("--docs", dest="docs_enabled", action="store_true",
                      default=None, help="serve /docs and /openapi.json")
    docs.add_argument("--no-docs", dest="docs_enabled", action="store_false",
                      default=None)
    parser.add_argument("--profile-server-url", default=None,
                        help="Static Profile Server base URL")
    parser.add_argument("--profile-timeout", default=None,
                        help="profile resolve timeout in seconds")
    parser.add_argument("--print-config", action="store_true",
                        help="validate, print the effective settings and exit")
    return parser


def _build(settings: RuntimeSettings, environ: Mapping[str, str]):
    """Everything that can fail on configuration, before any socket."""
    try:
        # Supply limits (ARSF_SUPPLY_MAX_JOBS, ARSF_CATALOGUE_TTL_SECONDS,
        # ARSF_CATALOGUE_REUSE_MARGIN_SECONDS) still come from the
        # environment; URL and timeout from `settings`.
        base = ProfileSupplier.from_environment(environ)
        # ARSF_PROFILE_SUPPLY_MODE: catalogue-1.1 (default since 2026-10-30)
        # or resolve-1.0 (explicit legacy). Never a silent fallback between
        # the two.
        supplier = build_supplier(supply_mode_from_environment(environ),
                                  settings.profile_server_url,
                                  timeout=settings.profile_timeout_seconds,
                                  max_concurrent_jobs=base.max_concurrent_jobs,
                                  catalogue_ttl=base.catalogue_ttl,
                                  reuse_margin=reuse_margin_from_environment(environ))
        engine = engine_from_environment(environ)
        # ARSF_DECISION_SOURCE: unconfigured (default) | pd-inprocess. A PD
        # that cannot be loaded at all is a configuration error here; a PD
        # that loads but is NOT_READY (OPA/Policy) starts and says so.
        control = control_from_environment(environ)
        app = create_app(
            supplier=supplier, engine=engine, control=control,
            pei_auth_token=(environ.get(ENV_PEI_TOKEN) or "").strip() or None,
            result_auth_token=(environ.get(ENV_RESULT_TOKEN) or "").strip() or None,
            control_auth_token=(environ.get(ENV_CONTROL_TOKEN) or "").strip() or None,
            enable_docs=settings.docs_enabled, state_environ=environ)
    except ValueError as exc:
        raise ConfigError(str(exc)) from None
    return app


def _token_state(environ: Mapping[str, str]) -> dict:
    present = {name: bool((environ.get(name) or "").strip())
               for name in (ENV_PEI_TOKEN, ENV_RESULT_TOKEN, ENV_CONTROL_TOKEN)}
    return {"pei_and_d1_reads": "enabled" if present[ENV_PEI_TOKEN]
            else "disabled (503)",
            "result_callback": "enabled" if present[ENV_RESULT_TOKEN]
            else "disabled (503)",
            "control_reads": "enabled" if present[ENV_CONTROL_TOKEN]
            else "disabled (503)"}


def _serve(app, host: str, port: int) -> None:
    import uvicorn
    uvicorn.run(app, host=host, port=port, workers=1, log_level="info")


def main(argv: Sequence[str] | None = None, *,
         environ: Mapping[str, str] | None = None,
         serve: Callable[..., None] = _serve) -> int:
    args = _parser().parse_args(argv)
    env = os.environ if environ is None else environ
    try:
        settings = resolve(
            {"host": args.host, "port": args.port,
             "docs_enabled": args.docs_enabled,
             "profile_server_url": args.profile_server_url,
             "profile_timeout_seconds": args.profile_timeout},
            env, args.config)
        app = _build(settings, env)
    except ConfigError as exc:
        print(f"runtime_api: configuration error: {exc}", file=sys.stderr)
        return 2
    control = app.state.control
    effective = {**settings.describe(), "state_backend": app.state.state_backend,
                 "endpoints": _token_state(env),
                 "control": {"decision_source": control.describe()},
                 # EV request 5: on/off only -- no key, token or digest exists here.
                 "evaluation": {"content_evidence":
                                "on" if content_evidence_from_environment(env) else "off",
                                # 2026-11-30, durable backend with the channel on only: key ids
                                # (label and check value). Never a secret.
                                **({"content_key_ids": app.state.engine.content_keys.key_ids}
                                   if getattr(app.state.engine, "content_keys", None) is not None else {})},
                 "profile_supply": {"mode": supply_mode_from_environment(env)},
                 # Restart protection (2026-11-05): registry on/off only; the
                 # epoch is per process and is logged at start, not printed here.
                 "session_registry": app.state.engine.session_registry.state}
    if args.print_config:
        print(json.dumps(effective, indent=2))
        control.close()
        return 0
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logger.info("starting on %s:%s (docs %s, profile supply %s, content evidence %s;"
                " sources %s)",
                settings.host, settings.port,
                "ON" if settings.docs_enabled else "off",
                "configured" if settings.profile_server_url else "UNCONFIGURED",
                effective["evaluation"]["content_evidence"],
                ",".join(f"{k}={v}" for k, v in settings.sources.items()))
    if not settings.loopback:
        logger.warning(
            "listening on a NON-loopback address. This is a development "
            "server: bearer tokens are a development guard, there is no TLS, "
            "and /healthz, /readyz, POST and status reads need no token.")
    source = effective["control"]["decision_source"]
    logger.log(logging.WARNING if control.source_state == "NOT_READY" else logging.INFO,
               "decision source: %s (%s%s)", source.get("mode"), control.source_state,
               "" if "checks" not in source else
               f"; policy {source.get('policy_version')}, opa {source.get('opa_version')}, checks "
               + ",".join(f"{k}={v}" for k, v in sorted(source["checks"].items())))
    try:
        serve(app, settings.host, settings.port)
    finally:
        control.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
