"""Canonical 01..13 tests, a PACKAGE so that `conftest` means this one.

Both this directory and the legacy `tests/` hold a `conftest.py`. Imported
under the bare name `conftest`, whichever pytest collected second silently
replaced the first and the legacy suite failed to import helpers it had always
had. The package name keeps them apart, and the tests here import their
fixtures relatively.
"""
