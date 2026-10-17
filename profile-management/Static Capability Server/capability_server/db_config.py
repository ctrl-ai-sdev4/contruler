"""Explicit project-root dotenv loading. Never log settings or driver exceptions."""
from dataclasses import dataclass, field
import os
from pathlib import Path

from .errors import RepositoryError

ROOT = Path(__file__).resolve().parent.parent
DB_ENV_NAMES = ("CAPABILITY_DB_HOST", "CAPABILITY_DB_PORT", "CAPABILITY_DB_NAME",
                "CAPABILITY_DB_USER", "CAPABILITY_DB_PASSWORD", "CAPABILITY_DB_SSLMODE")


def db_environment(env_file=ROOT / ".env", environ=None):
    from dotenv import dotenv_values
    # Do not expand ${...}: a literal password may contain these characters.
    try:
        values = dotenv_values(Path(env_file), encoding="utf-8-sig", interpolate=False)
    except Exception:
        raise RepositoryError("Could not load DB environment configuration.") from None
    environment = os.environ if environ is None else environ
    return {name: environment.get(name, values.get(name)) for name in DB_ENV_NAMES}


@dataclass(frozen=True)
class DatabaseSettings:
    host: str = field(repr=False)
    port: int = field(repr=False)
    dbname: str = field(repr=False)
    user: str = field(repr=False)
    password: str = field(repr=False)
    sslmode: str = field(repr=False)

    @classmethod
    def load(cls, env_file=ROOT / ".env", environ=None):
        values = db_environment(env_file, environ)
        missing = [name for name, value in values.items() if not value]
        if missing:
            raise RepositoryError("Missing DB configuration: " + ", ".join(missing))
        try:
            port = int(values["CAPABILITY_DB_PORT"])
            if not 1 <= port <= 65535:
                raise ValueError()
            mode = values["CAPABILITY_DB_SSLMODE"]
            if mode not in {"require", "verify-ca", "verify-full"}:
                raise ValueError()
        except (TypeError, ValueError):
            raise RepositoryError("Invalid DB port or SSL mode; encrypted SSL is required.") from None
        return cls(values["CAPABILITY_DB_HOST"], port, values["CAPABILITY_DB_NAME"],
                   values["CAPABILITY_DB_USER"], values["CAPABILITY_DB_PASSWORD"], mode)

    def connect(self):
        import psycopg
        try:
            return psycopg.connect(host=self.host, port=self.port, dbname=self.dbname,
                                   user=self.user, password=self.password, sslmode=self.sslmode,
                                   connect_timeout=10, options="-c statement_timeout=15000 -c timezone=UTC",
                                   application_name="static-capability-server")
        except psycopg.Error:
            # Suppress raw libpq diagnostics, including DSN / user-controlled values.
            raise RepositoryError("PostgreSQL connection failed; check credentials, TLS and network.") from None
