"""The native window, shown by pywebview in a process of its own.

NiceGUI's native mode opens the window only after the server has started, from a
process that imports NiceGUI again, which takes many seconds. This process only
imports pywebview, so it is started right away: the window shows a loading page
while NiceGUI is imported, which redirects to the console once it is up.

This module is run as a script (not with ``-m``, which would put the current
directory on ``sys.path``) and must only import the standard library and pywebview.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

_PAGE_BG = {False: "#f3f4f6", True: "#1b1e24"}  # --nc-page-bg of the light/dark theme
# the favicon of the page (icons/niceconsole.svg) in a format that pywebview can use
_ICON = (
    Path(__file__).parent
    / "icons"
    / ("niceconsole.ico" if sys.platform == "win32" else "niceconsole.png")
)


def open_window(
    url: str,
    *,
    title: str = "niceconsole",
    size: tuple[int, int] = (1000, 800),
    dark: bool | None = None,
) -> subprocess.Popen[bytes]:
    """Start the window process: it closes the window when its stdin is closed."""
    options = {
        "url": url,
        "title": title,
        "width": size[0],
        "height": size[1],
        "dark": dark,
    }
    return subprocess.Popen(
        [sys.executable, str(Path(__file__)), json.dumps(options)],
        stdin=subprocess.PIPE,
    )


def close_window(process: subprocess.Popen[bytes], timeout: float = 5) -> None:
    """Close the window (if it is still open) and wait for its process to end."""
    if process.poll() is None:
        try:
            process.stdin.close()  # type: ignore[union-attr]
        except OSError:
            pass
        try:
            process.wait(timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _system_dark() -> bool:
    if sys.platform == "win32":
        import winreg

        key_name = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_name) as key:
                return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
        except OSError:
            pass
    return False


def _main() -> None:
    options = json.loads(sys.argv[1])
    dark = options.pop("dark")
    if sys.platform == "win32":
        # Ctrl+C in the console is for the parent, which then closes the window
        import ctypes

        ctypes.windll.kernel32.SetConsoleCtrlHandler(None, True)
        # a taskbar button of its own, which shows the icon of the window instead
        # of the one of python.exe
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("niceconsole")

    import webview

    window = webview.create_window(
        **options,
        background_color=_PAGE_BG[_system_dark() if dark is None else dark],
        text_select=True,  # pywebview disables selecting (and so copying) text by default
    )

    def close_with_parent() -> None:
        # read the raw pipe until the parent closes it or exits: unlike sys.stdin, this
        # takes no lock, which would make the interpreter shutdown fail if the window
        # is closed by the user while this thread still waits
        stdin = sys.stdin.fileno()
        while os.read(stdin, 4096):
            pass
        window.destroy()

    threading.Thread(target=close_with_parent, daemon=True).start()
    webview.start(icon=str(_ICON))


if __name__ == "__main__":
    _main()
