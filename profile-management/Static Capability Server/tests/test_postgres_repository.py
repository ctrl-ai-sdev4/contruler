"""Offline PostgreSQL adapter regression tests. No live RDS credentials required."""
import copy
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import psycopg

from capability_server.db_config import DatabaseSettings, DB_ENV_NAMES
from capability_server.errors import RepositoryError
from capability_server.models import ToolIdentity
from capability_server.postgres_repository import PostgresProfileRepository, record_to_row, row_to_record
from capability_server.profiles import build_record, digest
from capability_server.settings import ROOT, Settings


class PostgresAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = json.loads((ROOT / "tests/fixtures/reference_profiles.json").read_text(encoding="utf-8"))
        raw = json.loads((ROOT / "google_workspace_tools.json").read_text(encoding="utf-8-sig"))
        tools = raw["tools"] if isinstance(raw, dict) else raw
        core = next(p for p in fixture["profiles"] if p["tool"] == "send_gmail_message")
        metadata = next(t for t in tools if t["name"] == core["tool"])
        cls.record = build_record(core, metadata, tools, {"name": "test-classifier", "version": "test-v1"})

    def setUp(self):
        self.identity = ToolIdentity.from_dict({"mcp_server_id": "google_workspace", "tool_name": "send_gmail_message"})
        self.settings = MagicMock()
        self.connection = self.settings.connect.return_value.__enter__.return_value
        self.repository = PostgresProfileRepository(self.settings)

    def test_round_trip_preserves_all_fields_and_digest(self):
        self.assertEqual(row_to_record(record_to_row(self.record)), self.record)

    def test_corrupt_axis_and_digest_are_rejected(self):
        for column, value in (("action", {}), ("integrity_digest", "sha256:" + "0" * 64), ("core_result", {})):
            row = record_to_row(self.record)
            row[column] = value
            with self.subTest(column=column), self.assertRaises((ValueError, KeyError, TypeError)):
                row_to_record(row)

    def test_unknown_profile_extension_is_not_silently_discarded(self):
        record = copy.deepcopy(self.record)
        record["profile"]["extension"] = {"evidence": "must survive"}
        record["integrity"]["profile_digest"] = digest(record["profile"])
        with self.assertRaises(ValueError):
            record_to_row(record)

    def test_db_failure_is_not_miss_and_does_not_leak_driver_message(self):
        self.settings.connect.side_effect = psycopg.OperationalError("test-secret-marker")
        with self.assertRaises(RepositoryError) as error:
            self.repository.get(self.identity)
        self.assertNotIn("test-secret-marker", str(error.exception))
        self.assertTrue(error.exception.__suppress_context__)

    def test_query_failure_is_not_miss(self):
        self.connection.execute.side_effect = psycopg.ProgrammingError("invalid SQL test marker")
        with self.assertRaises(RepositoryError):
            self.repository.get(self.identity)

    def test_empty_select_is_miss_and_identity_is_parameterized(self):
        self.connection.execute.return_value.fetchone.return_value = None
        self.assertIsNone(self.repository.get(self.identity))
        query, arguments = self.connection.execute.call_args.args
        self.assertIn("mcp_server_id = %s AND tool_name = %s", query)
        self.assertEqual(arguments, ("google_workspace", "send_gmail_message"))

    def test_existing_version_immutable_without_any_insert(self):
        other = copy.deepcopy(self.record)
        other["profile"]["expires_at"] = "2099-01-01T00:00:00Z"
        other["integrity"]["profile_digest"] = digest(other["profile"])
        with patch.object(self.repository, "_get", return_value=self.record), self.assertRaises(RepositoryError):
            self.repository.save(other)
        self.assertFalse(any("INSERT" in call.args[0] for call in self.connection.execute.call_args_list))

    def test_competing_miss_returns_original_issuance_and_digest(self):
        other = copy.deepcopy(self.record)
        from capability_server.profiles import timestamp
        other["profile"]["issued_at"] = (timestamp(other["profile"]["issued_at"]) + timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
        other["integrity"]["profile_digest"] = digest(other["profile"])
        with patch.object(self.repository, "_get", return_value=self.record):
            self.assertEqual(self.repository.save(other), self.record)
        self.assertFalse(any("INSERT" in call.args[0] for call in self.connection.execute.call_args_list))

    def test_conflict_with_inconsistent_pk_row_fails_closed(self):
        self.connection.execute.return_value.fetchone.side_effect = [None, record_to_row(self.record)]
        # First fetch is INSERT RETURNING (none); second is PK conflict lookup.
        other = copy.deepcopy(self.record)
        other["profile"]["expires_at"] = "2099-01-01T00:00:00Z"
        other["integrity"]["profile_digest"] = digest(other["profile"])
        with patch.object(self.repository, "_get", return_value=None), self.assertRaises(RepositoryError):
            self.repository.save(other)

    def test_dotenv_literal_password_environment_precedence_and_no_cwd_dependency(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "환경 설정.env"
            values = dict(zip(DB_ENV_NAMES, ("localhost", "5432", "testdb", "testuser", "literal${VALUE}", "require")))
            path.write_text("\n".join(k + "='" + v + "'" for k, v in values.items()), encoding="utf-8")
            settings = DatabaseSettings.load(path, environ={"CAPABILITY_DB_NAME": "override"})
            self.assertEqual(settings.password, "literal${VALUE}")
            self.assertEqual(settings.dbname, "override")
            self.assertNotIn("literal", repr(settings))
            self.assertNotIn("testuser", repr(settings))

    def test_empty_config_and_unencrypted_ssl_rejected_without_values(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / ".env"
            with self.assertRaises(RepositoryError):
                DatabaseSettings.load(path, environ={})
            values = dict(zip(DB_ENV_NAMES, ("localhost", "5432", "testdb", "testuser", "secret-marker", "disable")))
            with self.assertRaises(RepositoryError) as error:
                DatabaseSettings.load(path, environ=values)
            self.assertNotIn("secret-marker", str(error.exception))

    def test_runtime_defaults_to_postgres(self):
        self.assertEqual(Settings().repository_backend, "postgres")


if __name__ == "__main__":
    unittest.main()
