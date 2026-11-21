"""adapter/tools/ctrlai_install_check.py (2026-11-12). Normal discovery; files only in a TemporaryDirectory.

Host cases use reviewed source bytes in temporary directories and fixed manifest expectations.
"""
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import subprocess
import unittest
from contextlib import redirect_stdout

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("ctrlai_install_check", HERE.parents[0] / "tools" / "ctrlai_install_check.py")
ic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ic)
REPO = HERE.parents[1]
SRC = Path(os.environ.get("CTRLAI_HERMES_SOURCE_ROOT", REPO / "Hermes_0.22.2/hermes-agent"))

try:
    import yaml  # noqa: F401
    HAVE_YAML = True
except ImportError:
    HAVE_YAML = False


def settings(**over):
    s = {"ctrlai_execution_mode": "guard_control", "ctrlai_arsf_url": "https://contruler.example.invalid",
         "ctrlai_control_token": "control-placeholder-1", "ctrlai_result_token": "result-placeholder-2",
         "ctrlai_builtin_agent_id": "hermes-local-agent", "ctrlai_receipt_dir": "~/.hermes/ctrlai_receipts"}
    s.update(over)
    return {k: v for k, v in s.items() if v is not None}


class InstallCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "hermes"
        dst = self.home / "plugins" / "ctrlai_adapter"
        dst.mkdir(parents=True)
        for p in ic.REPO_PLUGIN.iterdir():
            if p.suffix in (".py", ".yaml"):
                shutil.copy(p, dst / p.name)
        self.dst = dst

    def config(self, **over):
        cfg = {"plugins": {"enabled": ["ctrlai_adapter"], "entries": {"ctrlai_adapter": {"settings": settings(**over)}}},
               "mcp_servers": {"notion": {}, "google_workspace": {}}}
        (self.home / "config.yaml").write_text(json.dumps(cfg))

    def run_check(self, *extra):
        out = io.StringIO()
        with redirect_stdout(out):
            code = ic.main(["--hermes-home", str(self.home), *extra])
        return code, out.getvalue()

    @unittest.skipUnless(HAVE_YAML, "PyYAML not installed")
    def test_config_plugin_and_mcp_names(self):
        self.config()
        code, out = self.run_check("--hermes-src", str(Path(self.tmp.name) / "none"),
                                   "--expect-mcp", "notion", "google_workspace")
        self.assertIn("PASS P1", out)
        self.assertIn("PASS C1 ctrlai_adapter is enabled", out)
        self.assertIn("ctrlai_control_token SET", out)
        self.assertNotIn("control-placeholder-1", out)
        self.assertIn("FAIL H2", out)                       # no Hermes source given
        self.assertEqual(1, code)

    @unittest.skipUnless(HAVE_YAML, "PyYAML not installed")
    def test_refusals(self):
        self.config(ctrlai_arsf_url="http://10.0.0.5:19710", ctrlai_result_token="control-placeholder-1",
                    ctrlai_execution_mode="pre_intake")
        (self.dst / "guard_control.py").write_text("# changed\n")
        _, out = self.run_check("--expect-mcp", "notion", "slack")
        self.assertIn("plain HTTP only to loopback", out)
        self.assertIn("tokens are the same value", out)
        self.assertIn("FAIL C2 ctrlai_execution_mode = 'pre_intake'", out)
        self.assertIn("FAIL P1", out)
        self.assertIn("no MCP server named 'slack'", out)

    def test_profile_warning(self):
        (self.home / "active_profile").write_text("coder\n")
        _, out = self.run_check()
        self.assertIn("sticky profile 'coder'", out)

    def copy_host(self):
        src = Path(self.tmp.name) / "src"
        for rel in ic.PATCH_FILES:
            dst = src / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(SRC / rel, dst)
        return src

    def patch_report(self, src):
        report = ic.Report()
        ic.check_patch(report, src)
        self.assertEqual(1, len(report.items))
        return report.items[0]

    def test_supported_hermes_source_has_an_explicit_patch_status(self):
        _, out = self.run_check("--hermes-src", str(SRC))
        self.assertTrue("PASS H2" in out or "WARN H2" in out)
        self.assertIn("PASS H3", out)

    def test_verified_five_file_bundle_and_installed_copy(self):
        expected = {"model_tools.py", "agent/tool_executor.py", "agent/agent_runtime_helpers.py",
                    "tools/registry.py", "agent/inline_tool_executors.py"}
        self.assertEqual(expected, set(ic.PATCH_FILES))
        for src in (SRC, self.copy_host()):
            result = self.patch_report(src)
            self.assertEqual("PASS", result['level'])
            self.assertEqual({rel: "PATCHED" for rel in expected}, result['files'])
            self.assertEqual("45185725c7700c2d8f49f5f12edc56d588d51ab4", result['source_commit'])

    def test_each_missing_file_is_refused(self):
        src = self.copy_host()
        for rel in ic.PATCH_FILES:
            with self.subTest(file=rel):
                path = src / rel
                path.unlink()
                result = self.patch_report(src)
                self.assertEqual("FAIL", result['level'])
                self.assertEqual("MISSING", result['files'][rel])
                shutil.copy(SRC / rel, path)

    def test_each_tampered_file_is_refused(self):
        src = self.copy_host()
        for rel in ic.PATCH_FILES:
            with self.subTest(file=rel):
                path = src / rel
                path.write_bytes(path.read_bytes() + b"\n# unreviewed change\n")
                result = self.patch_report(src)
                self.assertEqual("FAIL", result['level'])
                self.assertEqual("OTHER", result['files'][rel])
                shutil.copy(SRC / rel, path)

    def test_old_three_file_coverage_is_insufficient(self):
        src = self.copy_host()
        for rel in ("tools/registry.py", "agent/inline_tool_executors.py"):
            (src / rel).write_text("# unknown host version\n")
        result = self.patch_report(src)
        self.assertEqual("FAIL", result['level'])
        self.assertEqual(3, list(result['files'].values()).count("PATCHED"))
        self.assertEqual(2, list(result['files'].values()).count("OTHER"))

    def test_historical_and_current_versions_cannot_be_mixed(self):
        src = self.copy_host()
        old = subprocess.check_output(['git', 'show',
            '468a2183e6a7696b79374af58d78f33bd98cf53a:Hermes_0.22.2/hermes-agent/tools/registry.py'], cwd=REPO)
        (src / 'tools/registry.py').write_bytes(old)
        result = self.patch_report(src)
        self.assertEqual("FAIL", result['level'])
        self.assertEqual("OTHER", result['files']['tools/registry.py'])
        self.assertEqual(4, list(result['files'].values()).count("PATCHED"))

    def test_unknown_bundle_is_refused(self):
        src = self.copy_host()
        for rel in ic.PATCH_FILES:
            (src / rel).write_text("# unsupported source\n")
        result = self.patch_report(src)
        self.assertEqual("FAIL", result['level'])
        self.assertEqual({"OTHER"}, set(result['files'].values()))

    def test_h2_still_requires_supported_upstream_revision(self):
        src = self.copy_host()
        (src / '.git').mkdir()
        head = src / '.git/HEAD'
        head.write_text(ic.HERMES_COMMIT + '\n')
        report = ic.Report(); ic.check_source(report, src)
        self.assertEqual('PASS', report.items[0]['level'])
        head.write_text('0' * 40 + '\n')
        report = ic.Report(); ic.check_source(report, src)
        self.assertEqual('FAIL', report.items[0]['level'])

    def test_original_diagnostic_never_accepts_a_bundle(self):
        # Diagnostic-only mock; the positive bundle tests use actual source files.
        from unittest.mock import patch
        src = self.copy_host()
        actual = ic.sha
        def original(path, normalize=False):
            return ic.ORIGINAL_FILES.get(path.relative_to(src).as_posix(), actual(path, normalize))
        with patch.object(ic, 'sha', side_effect=original):
            result = self.patch_report(src)
        self.assertEqual('FAIL', result['level'])
        self.assertEqual(3, list(result['files'].values()).count('ORIGINAL'))


if __name__ == "__main__":
    unittest.main()
