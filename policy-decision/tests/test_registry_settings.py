"""registry 선언과 실제 설정 참조가 일치하는지 (Rule 카탈로그 초안 §7 항목 2).

Rule 파일과 그 파일이 import하는 lib 파일에서 `data.policy.<키>` 또는
`object.get(data.policy, ["<키>", ...])` 형태의 참조를 모아, registry의
settings(필수) + optional(있으면 쓰고 없어도 동작)에 다 들어 있는지 확인한다.
lib 파일 단위로 보므로 Rule이 실제로 안 쓰는 lib 값까지 잡힐 수 있다 (과잉 쪽). 그때는 optional로 선언한다.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

POLICY = Path(__file__).resolve().parents[1] / "policy"
RULES = POLICY / "rules"
LIB = POLICY / "lib"

needs_opa = pytest.mark.skipif(shutil.which("opa") is None, reason="opa not installed")

IMPORT = re.compile(r"^import data\.ctrlai\.lib\.(\w+)", re.M)
DOTTED = re.compile(r"\bdata\.policy\.(\w+)")
PATHED = re.compile(r"object\.get\(\s*data\.policy\s*,\s*\[\s*\"(\w+)\"")
META_KEYS = {"bundle_version", "enterprise_version"}


def registry() -> dict:
    out = subprocess.run(["opa", "eval", "-d", str(POLICY), "--format", "json", "data.ctrlai.registry.rules"],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out)["result"][0]["expressions"][0]["value"]


def sources_of(rule_file: Path) -> list[Path]:
    """Rule 파일 + 전이적으로 import하는 lib 파일."""
    seen: list[Path] = []
    todo = [rule_file]
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.append(f)
        todo += [LIB / f"{name}.rego" for name in IMPORT.findall(f.read_text())]
    return seen


def settings_read(rule_file: Path) -> set[str]:
    keys: set[str] = set()
    for f in sources_of(rule_file):
        text = "\n".join(line for line in f.read_text().splitlines() if not line.lstrip().startswith("#"))
        keys |= set(DOTTED.findall(text)) | set(PATHED.findall(text))
    return keys - META_KEYS


@needs_opa
@pytest.mark.parametrize("rule_id", sorted(registry()))
def test_rule_reads_only_declared_settings(rule_id: str):
    meta = registry()[rule_id]
    rule_file = RULES / meta["pkg"][0] / f"{meta['pkg'][1]}.rego"
    declared = set(meta["settings"]) | set(meta.get("optional", []))
    undeclared = settings_read(rule_file) - declared
    assert not undeclared, f"{rule_id} reads undeclared settings {sorted(undeclared)}; add to registry settings or optional"


@needs_opa
def test_registry_points_to_existing_files():
    for rule_id, meta in registry().items():
        assert (RULES / meta["pkg"][0] / f"{meta['pkg'][1]}.rego").is_file(), rule_id
