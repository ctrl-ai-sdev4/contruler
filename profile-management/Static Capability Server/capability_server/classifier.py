"""Adapter for the package-local, ARSF-derived Static Capability classifier."""
import hashlib
import threading
from pathlib import Path

from .errors import ClassificationError
from .repository import validate_profile

_BUNDLE_LOCK = threading.RLock()
BUNDLE_ROOT = Path(__file__).resolve().parent / "static_classifier"


class StaticClassifier:
    """Classify a complete snapshot using only files inside this server package."""

    def __init__(self, server_id: str):
        self.server_id = server_id
        self.last_classifier_info = None
        self._loaded_source_hash = None

    def _fingerprint(self, source_only=False):
        paths = list(BUNDLE_ROOT.glob("*.py"))
        if not source_only:
            paths.extend((BUNDLE_ROOT / "config").rglob("*.json"))
        fingerprint = hashlib.sha256()
        for path in sorted(paths):
            fingerprint.update(path.relative_to(BUNDLE_ROOT).as_posix().encode("utf-8") + b"\0")
            fingerprint.update(path.read_bytes() + b"\0")
        return "sha256:" + fingerprint.hexdigest()

    def _prepare(self):
        if not (BUNDLE_ROOT / "classifier.py").is_file():
            raise FileNotFoundError("Bundled static classifier is missing.")
        source_hash = self._fingerprint(source_only=True)
        if self._loaded_source_hash is not None and source_hash != self._loaded_source_hash:
            raise RuntimeError("Bundled classifier source changed; restart the server.")
        # Normal package-relative imports. No external checkout or import path changes.
        from .static_classifier import classifier, loader
        self._loaded_source_hash = source_hash
        config_root = BUNDLE_ROOT / "config"
        required = {
            "taxonomy": ("_meta", "action", "resource", "data", "scope", "side_effect",
                         "egress", "capability", "impact", "oauth_scope_map"),
            "rules": ("_defaults", "action.rules", "resource.rules", "data.rules", "egress.rules",
                      "side_effect.rules", "annotation.rules", "derivation"),
            "schema": ("static_profile.schema",),
        }
        for directory, names in required.items():
            for name in names:
                if not (config_root / directory / f"{name}.json").is_file():
                    raise FileNotFoundError(f"Missing bundled config: {directory}/{name}.json")
        version = self._fingerprint()
        config = loader.load_config(taxonomy_dir=config_root / "taxonomy", rules_dir=config_root / "rules",
                                    schema_path=config_root / "schema" / "static_profile.schema.json")
        if version != self._fingerprint():
            raise RuntimeError("Bundled classifier/config changed while loading.")
        return classifier, config, {"name": "arsf-static-classifier", "version": version}

    def check_ready(self):
        try:
            with _BUNDLE_LOCK:
                self._prepare()
        except Exception as exc:
            raise ClassificationError("Bundled static classifier/config is not ready.") from exc

    def classify_corpus(self, tools):
        try:
            with _BUNDLE_LOCK:
                classifier, config, info = self._prepare()
                # Keep full-corpus suppression and namespace inference unchanged.
                results = classifier.classify_tools(tools, config=config, server=self.server_id)
                index = classifier.by_identity(results)
                if set(index) != {(self.server_id, tool["name"]) for tool in tools} or len(results) != len(tools):
                    raise ValueError("Static output does not cover the full input corpus.")
                for profile in results:
                    validate_profile(profile)
                if info["version"] != self._fingerprint():
                    raise RuntimeError("Bundled classifier/config changed during classification.")
                self.last_classifier_info = info
                return index
        except Exception as exc:
            raise ClassificationError("Static Capability calculation failed for the full metadata corpus.") from exc
