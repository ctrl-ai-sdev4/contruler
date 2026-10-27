"""Atomic single-process fixture repository, separate from legacy profile JSON."""
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading

from .catalogue import source_key, validate_catalogue
from .errors import ProfileStoreUnavailable as RepositoryError


class JsonCatalogueRepository:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def _read(self) -> list[dict]:
        try:
            if not self.path.exists():
                return []
            doc = json.loads(self.path.read_text(encoding='utf-8'))
            if doc['format_version'] != 3:
                raise ValueError('Use a separate catalogue fixture file; legacy records are never overwritten')
            catalogues = doc['catalogues']
            seen, active = set(), set()
            for cat in catalogues:
                if cat['profile_schema_version'] == '1.1' and cat['status'] in {'ACTIVE','INACTIVE'}:
                    validate_catalogue(cat)
                if cat['catalogue_id'] in seen:
                    raise ValueError('Duplicate catalogue')
                seen.add(cat['catalogue_id'])
                if cat['status'] == 'ACTIVE':
                    key = source_key(cat['source'])
                    if key in active:
                        raise ValueError('Multiple active catalogues')
                    active.add(key)
            return catalogues
        except Exception:
            raise RepositoryError('Could not read a valid catalogue repository.') from None

    def _write(self, catalogues: list[dict]) -> None:
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent,
                                             delete=False, suffix='.tmp') as handle:
                temporary = Path(handle.name)
                json.dump({'format_version': 3, 'catalogues': catalogues}, handle, ensure_ascii=False, allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary:
                temporary.unlink(missing_ok=True)

    def save_catalogue(self, catalogue: dict) -> dict:
        with self._lock:
            try:
                validate_catalogue(catalogue)
                catalogues = self._read()
                existing = next((c for c in catalogues if c['catalogue_id'] == catalogue['catalogue_id']), None)
                if existing is not None:
                    return copy.deepcopy(existing)  # Never reactivate an older replay.
                new = copy.deepcopy(catalogue)
                for old in catalogues:
                    if source_key(old['source']) == source_key(new['source']) and old['status'] == 'ACTIVE':
                        old['status'] = 'INACTIVE'
                new.update(status='ACTIVE', activated_at=datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'))
                catalogues.append(new)
                self._write(catalogues)
                return copy.deepcopy(new)
            except Exception:
                raise RepositoryError('Atomic catalogue persistence failed.') from None

    def get_active(self, origin: str, source_id: str) -> dict | None:
        with self._lock:
            return next((c for c in self._read() if c['status'] == 'ACTIVE' and c['profile_schema_version'] == '1.1'
                         and source_key(c['source']) == (origin, source_id)), None)

    def get_catalogue(self, catalogue_id: str) -> dict | None:
        with self._lock:
            return next((c for c in self._read() if c['catalogue_id'] == catalogue_id), None)

    def get_version(self, profile_id: str, profile_version: str) -> dict | None:
        with self._lock:
            return next((r for c in self._read() for r in c['profiles']
                         if (r['profile']['profile_id'], r['profile']['profile_version']) == (profile_id, profile_version)), None)

    def check_ready(self) -> None:
        with self._lock:
            self._read()
