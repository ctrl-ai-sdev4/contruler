"""Loading of taxonomy / rules / schema.

All configuration comes from data files; the code holds no knowledge of any
particular MCP server.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from arsf_paths import PROFILE_SCHEMA as SCHEMA_PATH, RULES_DIR, TAXONOMY_DIR  # noqa: E402


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Config:
    """Bundle of every data file the profiler uses."""

    taxonomy: dict[str, Any]
    rules: dict[str, Any]
    schema: dict[str, Any]

    # --- derived from _meta ----------------------------------------------
    @property
    def meta(self) -> dict[str, Any]:
        return self.taxonomy["_meta"]

    @property
    def tier_of(self) -> dict[str, int]:
        return {s["source"]: s["tier"] for s in self.meta["source_trust_order"]}

    @property
    def max_weight(self) -> dict[str, float]:
        return {s["source"]: s["max_weight"] for s in self.meta["source_trust_order"]}

    @property
    def stage_fill_policy(self) -> dict[str, Any]:
        """Which axes the static stage may fill, and what an empty value means.

        Read from data with no fallback on purpose. A default here would make a
        test pass whether or not the file was read -- the failure mode this
        project has already hit five times.
        """
        return self.meta["stage_fill_policy"]

    @property
    def deferred_axes(self) -> dict[str, str]:
        """Axes the static stage records candidates for but never asserts."""
        return dict(self.stage_fill_policy["deferred_axes"])

    @property
    def derivation_may_fill(self) -> frozenset[str]:
        """Axes the ACTION derivation table is still permitted to fill."""
        return frozenset(self.stage_fill_policy["derivation_may_fill"])

    @property
    def not_produced_here(self) -> dict[str, str]:
        """Axes the static stage does not produce at all."""
        return dict(self.stage_fill_policy["not_produced_here"])

    @property
    def confidence_cap(self) -> float:
        return float(self.meta["fusion"]["confidence_cap"])

    def all_rules(self) -> list[dict[str, Any]]:
        """Flatten the rules from every rules file into a single list."""
        out: list[dict[str, Any]] = []
        for doc in self.rules.values():
            out.extend(doc.get("rules", []))
        return out

    def rules_for(self, axis: str) -> list[dict[str, Any]]:
        return [r for r in self.all_rules() if r.get("axis") == axis]


def load_config(taxonomy_dir: Path = TAXONOMY_DIR,
                rules_dir: Path = RULES_DIR,
                schema_path: Path = SCHEMA_PATH) -> Config:
    """Read taxonomy/*.json, rules/*.json and the profile schema."""
    taxonomy = {p.stem: _read(p) for p in sorted(taxonomy_dir.glob("*.json"))}
    rules = {p.stem: _read(p) for p in sorted(rules_dir.glob("*.json"))} if rules_dir.exists() else {}
    schema = _read(schema_path) if schema_path.exists() else {}
    return Config(taxonomy=taxonomy, rules=rules, schema=schema)


@lru_cache(maxsize=1)
def default_config() -> Config:
    """Config singleton loaded from the default locations."""
    return load_config()
