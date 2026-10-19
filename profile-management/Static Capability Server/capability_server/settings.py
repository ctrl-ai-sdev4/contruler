from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    metadata_path: Path = ROOT / "google_workspace_tools.json"
    repository_path: Path = ROOT / "data" / "static_capability_profiles.json"
    server_id: str = "google_workspace"
    mcp_server_version: str | None = None
    repository_backend: str = "postgres"

    def __post_init__(self):
        if self.repository_backend not in {"postgres", "json-fixture"}:
            raise ValueError("Unknown repository backend.")
        for field in ("metadata_path", "repository_path"):
            object.__setattr__(self, field, Path(getattr(self, field)).resolve())
        if self.metadata_path == self.repository_path:
            raise ValueError("Metadata snapshot and profile repository must be different files.")
        if not self.server_id or self.server_id != self.server_id.strip():
            raise ValueError("server_id must be a non-empty identity without surrounding whitespace.")
        if self.mcp_server_version is not None and (not self.mcp_server_version or self.mcp_server_version != self.mcp_server_version.strip()):
            raise ValueError("mcp_server_version must be a non-empty version when configured.")
