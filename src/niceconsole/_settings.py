"""The default settings, which the settings dialog of the console changes.

They are read at startup, before anything slow is imported, so this module only
imports the standard library.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, fields
from pathlib import Path

MODES = ("native", "browser")
THEMES = ("auto", "light", "dark")
FONT_SIZES = tuple(size / 2 for size in range(20, 37))  # 10 to 18 px


@dataclass
class Settings:
    mode: str = "native"  # where `niceconsole` without a mode shows the console
    theme: str = "auto"  # "auto" follows the system
    compact: bool = False
    font_size: float = 12.5  # of the code and the text outputs, in px

    @property
    def dark(self) -> bool | None:
        """The theme as NiceGUI takes it: None follows the system."""
        return {"auto": None, "light": False, "dark": True}[self.theme]


def _is_size(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


_VALID: dict[str, Callable[[object], bool]] = {
    "mode": lambda value: value in MODES,
    "theme": lambda value: value in THEMES,
    "compact": lambda value: isinstance(value, bool),
    "font_size": lambda value: _is_size(value) and 8 <= value <= 32,  # type: ignore[operator]
}


def settings_path() -> Path:
    """The settings file, in the configuration directory of the user."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "niceconsole" / "settings.json"


def load_settings(path: Path | None = None) -> Settings:
    """Read the settings: missing or invalid values are left at their defaults."""
    path = path or settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Settings()
    except (OSError, ValueError) as e:
        print(f"niceconsole: ignoring the settings file {path}: {e}", file=sys.stderr)
        return Settings()
    if not isinstance(data, dict):
        return Settings()
    values = {
        field.name: data[field.name]
        for field in fields(Settings)
        if field.name in data and _VALID[field.name](data[field.name])
    }
    if "font_size" in values:
        values["font_size"] = float(values["font_size"])
    return Settings(**values)


def save_settings(settings: Settings, path: Path | None = None) -> None:
    """Write the settings (atomically, so that a failure keeps the old file)."""
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(asdict(settings), indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)
