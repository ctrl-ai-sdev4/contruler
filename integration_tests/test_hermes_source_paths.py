"""Source-root regressions; no Agent, Tool, Guard or provider execution.

Path configuration cases load the complete local modules under non-main names;
they never call prepare_sources() in this process. The environment-clear case
copies only HERMES_MODULES source files and calls the unmodified guarded setup
in a disposable -I -S -B child. That child cannot install hooks in this runner.
Metadata relocation reads only the three named Hermes Python sources as AST
data. These source-dependent cases fail, rather than skip/fallback, if missing.
Tests were written without being executed in the implementation step.
"""
import builtins
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SOURCE_ENV = "CTRLAI_HERMES_SOURCE_ROOT"
METADATA_MODULE = ROOT / "integration_tests/terminal_metadata.py"
DISPATCH_MODULE = ROOT / "adapter/tests/test_allow_hermes_dispatch.py"
TARGETS = (METADATA_MODULE, DISPATCH_MODULE)


def prepared_module(path):
    """Compile a whole local module, without bytecode caches or main execution."""
    module = ModuleType("_ctrlai_path_regression_" + path.stem)
    module.__file__ = str(path)
    module.__package__ = ""
    return module, compile(path.read_bytes(), str(path), "exec")


def load_module(path):
    module, code = prepared_module(path)
    exec(code, module.__dict__)
    return module


def selected_root(module, path):
    return module.HERMES_SOURCE.parent.parent if path == METADATA_MODULE else module.HERMES_SOURCE


def load_two_tool_module(metadata):
    # Bind just this import and restore just this entry; retain normal dependency
    # imports instead of replacing/evicting an entire process module cache.
    missing = object()
    previous = sys.modules.get("terminal_metadata", missing)
    sys.modules["terminal_metadata"] = metadata
    try:
        return load_module(ROOT / "integration_tests/two_tool_metadata.py")
    finally:
        if previous is missing:
            del sys.modules["terminal_metadata"]
        else:
            sys.modules["terminal_metadata"] = previous


DISPATCH_PROBE = r'''
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
from types import ModuleType

assert sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode
script, expected = Path(sys.argv[1]), Path(sys.argv[2])
module = ModuleType('_ctrlai_isolated_dispatch_path_probe')
module.__file__ = str(script)
module.__package__ = ''
exec(compile(script.read_bytes(), str(script), 'exec'), module.__dict__)
assert module.HERMES_SOURCE == expected
with ExitStack() as stack:
    module.prepare_sources(stack)
    result = {
        'selected_source_unchanged': module.HERMES_SOURCE == expected,
        'source_variable_cleared': 'CTRLAI_HERMES_SOURCE_ROOT' not in os.environ,
        'only_synthetic_home': dict(os.environ) == {'HERMES_HOME': module.SYNTHETIC_HOME},
        'builtin_identity_loaded': 'ctrlai_adapter.builtin_identity' in sys.modules,
    }
    assert all(result.values()), 'isolated source configuration mismatch'
    assert not module.VIOLATIONS, 'guarded setup attempted a forbidden operation'
print('CTRLAI_SOURCE_PATH_PROBE ' + json.dumps(result, sort_keys=True))
'''


class HermesSourcePathTests(unittest.TestCase):
    def assert_selection(self, environment, expected):
        for path in TARGETS:
            with self.subTest(module=path.name), patch.dict(os.environ, environment, clear=True):
                module = load_module(path)
                self.assertEqual(expected, selected_root(module, path))

    def test_unset_variable_uses_user_home(self):
        home = Path("/__ctrlai_path_home__")
        with patch.object(Path, "home", return_value=home):
            self.assert_selection({}, home / ".hermes/hermes-agent")

    def test_explicit_absolute_root(self):
        root = Path("/__ctrlai_sources__/hermes-agent")
        self.assert_selection({SOURCE_ENV: str(root)}, root)

    def test_spaces_in_absolute_root_are_preserved(self):
        root = Path("/__ctrlai_sources__/ source tree with spaces ")
        self.assert_selection({SOURCE_ENV: str(root)}, root)

    def test_tilde_expands_against_home(self):
        home = Path("/__ctrlai_tilde_home__")
        self.assert_selection({"HOME": str(home), SOURCE_ENV: "~/source tree"},
                              home / "source tree")

    def test_empty_and_whitespace_values_are_rejected(self):
        for value in ("", " ", "\t\n"):
            for path in TARGETS:
                with self.subTest(module=path.name, value=value), \
                     patch.dict(os.environ, {SOURCE_ENV: value}, clear=True):
                    with self.assertRaisesRegex(ValueError, SOURCE_ENV):
                        load_module(path)

    def test_relative_paths_are_rejected(self):
        for value in ("hermes-agent", "./hermes-agent", "../hermes-agent", "$HOME/hermes-agent"):
            for path in TARGETS:
                with self.subTest(module=path.name, value=value), \
                     patch.dict(os.environ, {SOURCE_ENV: value}, clear=True):
                    with self.assertRaisesRegex(ValueError, SOURCE_ENV):
                        load_module(path)

    def test_embedded_variable_text_is_not_expanded(self):
        root = Path("/__ctrlai_sources__/$SOURCE_LOCATION/hermes-agent")
        self.assert_selection({SOURCE_ENV: str(root), "SOURCE_LOCATION": "different"}, root)

    def test_hermes_home_is_not_the_source_root(self):
        home = Path("/__ctrlai_login_home__")
        with patch.object(Path, "home", return_value=home):
            self.assert_selection({"HERMES_HOME": "/__ctrlai_state_home__"},
                                  home / ".hermes/hermes-agent")
        root = Path("/__ctrlai_explicit_source__")
        self.assert_selection({SOURCE_ENV: str(root), "HERMES_HOME": "/__ctrlai_state_home__"}, root)

    def test_missing_root_does_not_fall_back(self):
        with TemporaryDirectory(prefix="ctrlai-missing-source-") as directory:
            root = Path(directory) / "missing source"
            self.assertFalse(root.exists())
            with patch.dict(os.environ, {SOURCE_ENV: str(root)}, clear=True):
                metadata = load_module(METADATA_MODULE)
                dispatch = load_module(DISPATCH_MODULE)
            self.assertEqual(root, selected_root(metadata, METADATA_MODULE))
            self.assertEqual(root, dispatch.HERMES_SOURCE)
            with self.assertRaises(FileNotFoundError):
                metadata.extract_terminal_metadata()
            # No setup, audit hook or Hermes execution: the absent source must
            # fail at the original loader's read, rather than select a default.
            loader = dispatch.SourceOnlyLoader(root / "model_tools.py")
            with self.assertRaises(FileNotFoundError):
                loader.exec_module(ModuleType("_ctrlai_missing_source"))

    def test_import_snapshot_and_existing_function_defaults_are_retained(self):
        root = Path("/__ctrlai_initial_source__")
        with patch.dict(os.environ, {SOURCE_ENV: str(root)}, clear=True):
            metadata = load_module(METADATA_MODULE)
            dispatch = load_module(DISPATCH_MODULE)
            two_tools = load_two_tool_module(metadata)
            os.environ[SOURCE_ENV] = "/__ctrlai_later_source__"
            self.assertEqual(root / "tools/terminal_tool.py", metadata.HERMES_SOURCE)
            self.assertEqual(root, dispatch.HERMES_SOURCE)
            self.assertEqual((metadata.HERMES_SOURCE,), metadata.extract_terminal_metadata.__defaults__)
            self.assertEqual(root / "tools", two_tools.TOOLS_ROOT)
            self.assertEqual((two_tools.TOOLS_ROOT,), two_tools.extract_read_file_metadata.__defaults__)
            self.assertEqual((two_tools.TOOLS_ROOT,), two_tools.load_demo_metadata.__defaults__)

    def test_import_does_not_read_hermes_sources_or_start_processes(self):
        real_import = builtins.__import__

        def no_hermes_import(name, *args, **kwargs):
            if name.split(".", 1)[0] in {
                "hermes_constants", "registration_lifecycle", "toolsets", "tools", "model_tools", "hermes_cli",
            }:
                raise AssertionError("Hermes import forbidden")
            return real_import(name, *args, **kwargs)

        for path in TARGETS:
            module, code = prepared_module(path)
            with self.subTest(module=path.name), \
                 patch.dict(os.environ, {SOURCE_ENV: "/__ctrlai_unread_source__"}, clear=True), \
                 patch.object(Path, "read_bytes", side_effect=AssertionError("source read forbidden")), \
                 patch.object(Path, "read_text", side_effect=AssertionError("source read forbidden")), \
                 patch.object(Path, "open", side_effect=AssertionError("source read forbidden")), \
                 patch("builtins.open", side_effect=AssertionError("file read forbidden")), \
                 patch("io.open", side_effect=AssertionError("file read forbidden")), \
                 patch.object(subprocess, "Popen", side_effect=AssertionError("process forbidden")), \
                 patch.object(builtins, "__import__", side_effect=no_hermes_import):
                exec(code, module.__dict__)
                self.assertEqual(Path("/__ctrlai_unread_source__"), selected_root(module, path))

    def test_relocated_hermes_metadata_and_hashes_are_identical(self):
        metadata = load_module(METADATA_MODULE)
        original = load_two_tool_module(metadata)
        source_root = metadata.HERMES_SOURCE.parent.parent
        with TemporaryDirectory(prefix="ctrlai metadata relocation ") as directory:
            relocated = Path(directory) / "Hermes source with spaces"
            (relocated / "tools").mkdir(parents=True)
            for name in ("terminal_tool.py", "file_tools.py", "file_operations_common.py"):
                shutil.copyfile(source_root / "tools" / name, relocated / "tools" / name)
            with patch.dict(os.environ, {SOURCE_ENV: str(relocated)}, clear=True):
                moved_metadata = load_module(METADATA_MODULE)
                moved_tools = load_two_tool_module(moved_metadata)
            with patch.object(subprocess, "Popen", side_effect=AssertionError("process forbidden")):
                self.assertEqual(metadata.extract_terminal_metadata(),
                                 moved_metadata.extract_terminal_metadata())
                self.assertEqual(original.load_demo_metadata(), moved_tools.load_demo_metadata())
                self.assertEqual(original.extract_read_file_metadata(),
                                 moved_tools.extract_read_file_metadata())

    def test_dispatch_setup_keeps_selected_root_after_environment_clear_in_isolated_child(self):
        # The parent only defines the fixture classes. All irreversible audit
        # hooks and real Hermes source loading happen in the guarded child.
        dispatch = load_module(DISPATCH_MODULE)
        with TemporaryDirectory(prefix="ctrlai dispatch relocation ") as directory:
            relocated = Path(directory) / "Hermes source with spaces"
            relocated.mkdir()
            for name in dispatch.HERMES_MODULES:
                relative = Path(*name.split(".")).with_suffix(".py")
                destination = relocated / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(dispatch.HERMES_SOURCE / relative, destination)
            result = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-c", DISPATCH_PROBE,
                 str(DISPATCH_MODULE), str(relocated)],
                env={SOURCE_ENV: str(relocated), "HOME": str(Path(directory) / "unused home")},
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            marker = "CTRLAI_SOURCE_PATH_PROBE "
            observations = [line[len(marker):] for line in result.stdout.splitlines() if line.startswith(marker)]
            self.assertEqual(1, len(observations), "missing or duplicate isolated probe result")
            self.assertEqual({
                "selected_source_unchanged": True,
                "source_variable_cleared": True,
                "only_synthetic_home": True,
                "builtin_identity_loaded": True,
            }, json.loads(observations[0]))


if __name__ == "__main__":
    unittest.main()
