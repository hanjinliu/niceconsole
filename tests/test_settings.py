from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from niceconsole._cli import _parse_args
from niceconsole._settings import Settings, load_settings, save_settings, settings_path


def test_missing_file_gives_the_defaults(tmp_path: Path):
    assert load_settings(tmp_path / "settings.json") == Settings()


def test_save_and_load(tmp_path: Path):
    path = tmp_path / "new" / "settings.json"
    settings = Settings(mode="browser", theme="dark", compact=True, font_size=14)
    save_settings(settings, path)
    assert load_settings(path) == settings
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ({"mode": "nogui", "theme": "blue"}, Settings()),
        ({"compact": "yes", "font_size": True}, Settings()),
        ({"font_size": 100}, Settings()),
        ({"font_size": 13, "unknown": 1}, Settings(font_size=13.0)),
        ({"theme": "light", "compact": True}, Settings(theme="light", compact=True)),
        ([1, 2], Settings()),
    ],
)
def test_invalid_values_are_ignored(tmp_path: Path, data, expected: Settings):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    loaded = load_settings(path)
    assert loaded == expected
    assert isinstance(loaded.font_size, float)


def test_broken_file_gives_the_defaults(tmp_path: Path, capsys):
    path = tmp_path / "settings.json"
    path.write_text("{not json", encoding="utf-8")
    assert load_settings(path) == Settings()
    assert "ignoring the settings file" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("theme", "dark"), [("auto", None), ("light", False), ("dark", True)]
)
def test_dark(theme: str, dark: bool | None):
    assert Settings(theme=theme).dark is dark


def test_settings_path(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert settings_path() == tmp_path / "niceconsole" / "settings.json"
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    assert settings_path() == tmp_path / "config" / "niceconsole" / "settings.json"


def test_mode_defaults_to_the_settings():
    assert _parse_args([]).mode is None
    assert _parse_args(["browser", "--port", "8000"]).mode == "browser"


@pytest.mark.parametrize("option", ["--dark", "--light", "--compact"])
def test_removed_options(option: str):
    with pytest.raises(SystemExit):
        _parse_args([option])
