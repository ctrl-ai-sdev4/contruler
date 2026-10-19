"""Architecture regression tests; no external reference checkout is required."""
from dataclasses import fields
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from capability_server.classifier import BUNDLE_ROOT
from capability_server.errors import MetadataSourceError
from capability_server.metadata import SnapshotMetadataProvider
from capability_server.settings import ROOT, Settings
from scripts.verify_standalone import audit_runtime_sources, verify_isolated


class IndependenceTests(unittest.TestCase):
    def test_41_runtime_ast_has_no_external_imports_or_path_mutation(self):
        self.assertGreaterEqual(len(audit_runtime_sources(ROOT)), 26)

    def test_42_bundled_static_files_match_development_manifest(self):
        manifest = json.loads((BUNDLE_ROOT / "SOURCE_MANIFEST.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["files"]), 33)
        for item in manifest["files"]:
            with self.subTest(file=item["target"]):
                actual = hashlib.sha256((BUNDLE_ROOT / item["target"]).read_bytes()).hexdigest()
                self.assertEqual(actual, item["bundled_sha256"])

    def test_43_runtime_evaluation_and_decision_modules_not_bundled(self):
        for module in ("runtime", "result", "trajectory", "edge", "relation", "flow", "content", "evaluation", "policy"):
            self.assertFalse((BUNDLE_ROOT / f"{module}.py").exists(), module)

    def test_44_no_external_core_setting(self):
        self.assertNotIn("core_root", {field.name for field in fields(Settings)})

    def test_45_metadata_missing_parse_and_shape_have_distinct_reasons(self):
        with tempfile.TemporaryDirectory(prefix="metadata-errors-") as directory:
            path = Path(directory) / "metadata.json"
            provider = SnapshotMetadataProvider(path, "google_workspace")
            for content, expected in ((None, "METADATA_NOT_FOUND"), ("{bad", "METADATA_PARSE_ERROR"),
                                      ("{}", "METADATA_INVALID_FORMAT")):
                if content is not None:
                    path.write_text(content, encoding="utf-8")
                with self.subTest(reason=expected), self.assertRaises(MetadataSourceError) as failure:
                    provider.load()
                self.assertEqual(failure.exception.reason_code, expected)

    def test_46_isolated_deployment_generates_and_hits_without_reference(self):
        with tempfile.TemporaryDirectory(prefix="independence-regression-") as directory:
            report = verify_isolated(Path(directory))
            self.assertTrue(report["passed"])
            self.assertTrue(report["checks"]["no_reference_access_attempts"])
            self.assertEqual(len(report["comparisons"]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
