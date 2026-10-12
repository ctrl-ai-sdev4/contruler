"""Fixed filenames under `output/canonical/`, written atomically.

The legacy 17 under `output/` are NOT touched and NOT deleted. They are the
private-tree generator's artifacts and answer a different question; deleting
them to make room would destroy the only record of what the old path produced.
"""

from __future__ import annotations

from pathlib import Path

from .canonical_io import (ARTIFACT_FILENAMES, CANONICAL_DIR, artifact_path,
                           dump_json, write_atomic)


def export(number: int, data: dict, *, directory: Path | None = None) -> Path:
    return write_atomic(artifact_path(number, directory=directory), dump_json(data))


def export_all(artifacts: dict, *, directory: Path | None = None) -> list[Path]:
    return [export(n, artifacts[n], directory=directory) for n in sorted(artifacts)]


def expected_paths(directory: Path | None = None) -> list[Path]:
    base = Path(directory or CANONICAL_DIR)
    return [base / name for _, name in sorted(ARTIFACT_FILENAMES.items())]
