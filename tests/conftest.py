"""Shared test configuration.

The main window reads and writes its settings file — the geometry it saves on close among them —
at the platform's default location when built without an explicit `settings_path`. Tests must
never touch the developer's real settings, so the default location points at a per-test temporary
directory instead.
"""

import pytest


@pytest.fixture(autouse=True)
def isolated_settings_path(tmp_path, monkeypatch):
    """Point the window's default settings location at this test's temporary directory."""
    monkeypatch.setattr(
        "discpilot.ui.main_window._default_settings_path", lambda: tmp_path / "settings.json"
    )