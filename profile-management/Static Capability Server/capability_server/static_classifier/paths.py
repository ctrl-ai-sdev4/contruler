"""Package-local paths for the bundled static classifier and configuration."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "config"
TAXONOMY_DIR = CONFIG / "taxonomy"
RULES_DIR = CONFIG / "rules"
PROFILE_SCHEMA = CONFIG / "schema" / "static_profile.schema.json"
