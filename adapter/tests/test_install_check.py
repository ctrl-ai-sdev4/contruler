"""adapter/tools/ctrlai_install_check.py (2026-11-12). Normal discovery; files only in a TemporaryDirectory.

The Hermes-source cases use CTRLAI_HERMES_SOURCE_ROOT (the same original d923a5eb tree the dispatch
tests use) when it is set; otherwise they skip.
"""
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("ctrlai_install_check", HERE.parents[0] / "tools" / "ctrlai_install_check.py")
ic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ic)
SRC = os.environ.get("CTRLAI_HERMES_SOURCE_ROOT")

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

    @unittest.skipUnless(SRC, "CTRLAI_HERMES_SOURCE_ROOT not set")
    def test_supported_hermes_source_has_an_explicit_patch_status(self):
        _, out = self.run_check("--hermes-src", SRC)
        self.assertTrue("PASS H2" in out or "WARN H2" in out)
        self.assertTrue("ORIGINAL d923a5eb bytes" in out or "PASS H3" in out)
        self.assertNotIn("mixed, missing or changed", out)

    @unittest.skipUnless(SRC, "CTRLAI_HERMES_SOURCE_ROOT not set")
    def test_mixed_patch_state_is_refused(self):
        src = Path(self.tmp.name) / "src"
        (src / "agent").mkdir(parents=True)
        for rel in ic.PATCH_FILES:
            shutil.copy(Path(SRC) / rel, src / rel)
        (src / "model_tools.py").write_text("# user edit\n")
        _, out = self.run_check("--hermes-src", str(src))
        self.assertIn("mixed, missing or changed", out)


if __name__ == "__main__":
    unittest.main()
