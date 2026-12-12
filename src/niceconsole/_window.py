"""The native window, shown by pywebview in a process of its own.

NiceGUI's native mode opens the window only after the server has started, from a
process that imports NiceGUI again, which takes many seconds. This process only
imports pywebview, so it is started right away: the window shows a loading page
while NiceGUI is imported, which redirects to the console once it is up.

On Windows, the window has no title bar: the header of the page replaces it, with
buttons that call the methods of ``WindowApi`` (see js/window.js).

This module is run as a script (not with ``-m``, which would put the current
directory on ``sys.path``) and must only import the standard library and pywebview.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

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


class WindowApi:
    """The window buttons of the page, called as ``window.pywebview.api.<name>()``.

    pywebview exposes the public methods only.
    """

    def __init__(self) -> None:
        self._window: Any = None
        self._hwnd = 0
        self._frameless = False

    def frameless(self) -> bool:
        """Whether the title bar is hidden, so that the page shows the buttons."""
        return self._frameless

    def maximized(self) -> bool:
        if sys.platform == "win32" and self._hwnd:
            import ctypes

            return bool(ctypes.windll.user32.IsZoomed(self._hwnd))
        return False

    def minimize(self) -> None:
        self._window.minimize()

    def toggle_maximize(self) -> None:
        if self.maximized():
            self._window.restore()
        else:
            self._window.maximize()

    def close(self) -> None:
        self._window.destroy()


def _hide_title_bar(hwnd: int) -> Callable[[], None]:
    """Extend the client area of a window over its title bar (Windows only).

    Unlike a frameless window, the window keeps its borders, so that it can still be
    resized (except at the top), and its shadow, and it still snaps to the edges of
    the screen. Returns a function that shows the title bar again.
    """
    import ctypes
    from ctypes import wintypes as wt

    user32 = ctypes.windll.user32
    user32.SetWindowLongPtrW.restype = ctypes.c_void_p
    user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
    user32.CallWindowProcW.restype = ctypes.c_ssize_t
    user32.CallWindowProcW.argtypes = [
        ctypes.c_void_p,
        wt.HWND,
        wt.UINT,
        wt.WPARAM,
        wt.LPARAM,
    ]
    wndproc_type = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM
    )

    class WindowPos(ctypes.Structure):
        _fields_ = [
            ("hwnd", wt.HWND),
            ("after", wt.HWND),
            ("x", ctypes.c_int),
            ("y", ctypes.c_int),
            ("cx", ctypes.c_int),
            ("cy", ctypes.c_int),
            ("flags", wt.UINT),
        ]

    wm_nccalcsize, wm_windowposchanging, wm_windowposchanged = 0x83, 0x46, 0x47
    swp_nosize, swp_nomove, swp_framechanged = 0x1, 0x2, 0x20
    swp_update_frame = swp_framechanged | swp_nomove | swp_nosize | 0x4 | 0x10
    state = {"shown": (False, False), "restoring": False}

    def wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == wm_nccalcsize and wparam:
            # the first member of NCCALCSIZE_PARAMS is the new client area
            client = ctypes.cast(lparam, ctypes.POINTER(wt.RECT)).contents
            top = client.top
            result = user32.CallWindowProcW(old, hwnd, msg, wparam, lparam)
            client.top = top  # no title bar, but the other borders
            if user32.IsZoomed(hwnd):  # it overhangs the screen by its border
                dpi = user32.GetDpiForWindow(hwnd)
                client.top += user32.GetSystemMetricsForDpi(33, dpi)  # SM_CYFRAME
                client.top += user32.GetSystemMetricsForDpi(92, dpi)  # padded border
            return result
        if msg == wm_windowposchanged:
            shown = (bool(user32.IsZoomed(hwnd)), bool(user32.IsIconic(hwnd)))
            normal = (False, False)
            state["restoring"] = shown == normal and state["shown"] != normal
            state["shown"] = shown
            try:
                return user32.CallWindowProcW(old, hwnd, msg, wparam, lparam)
            finally:
                state["restoring"] = False
        if msg == wm_windowposchanging and state["restoring"]:
            # WinForms makes a restored window taller, by the title bar it expects
            pos = ctypes.cast(lparam, ctypes.POINTER(WindowPos)).contents
            pos.flags |= swp_nosize | swp_nomove
        return user32.CallWindowProcW(old, hwnd, msg, wparam, lparam)

    proc = wndproc_type(wndproc)
    old = user32.SetWindowLongPtrW(hwnd, -4, ctypes.cast(proc, ctypes.c_void_p))
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, swp_update_frame)

    def show_title_bar() -> None:
        user32.SetWindowLongPtrW(hwnd, -4, old)
        user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, swp_update_frame)
        del proc_alive[:]

    proc_alive = [proc]  # the callback must outlive the window procedure
    return show_title_bar


def _use_page_as_title_bar(window: Any, api: WindowApi) -> None:
    """Hide the title bar of the window: called before it is shown (on Windows)."""
    form = window.native
    api._hwnd = form.Handle.ToInt64()
    show_title_bar = _hide_title_bar(api._hwnd)
    api._frameless = True

    def on_webview_ready(sender: Any, _: Any) -> None:
        try:
            # the regions of the page styled with `app-region: drag` act as the title
            # bar: they move the window, and maximize it when double-clicked. This
            # applies to the renderer processes started later: the loading page is on
            # another host than the console, so the console gets a new one (_cli.py)
            sender.CoreWebView2.Settings.IsNonClientRegionSupportEnabled = True
        except Exception:  # an old WebView2 runtime: keep the title bar
            api._frameless = False
            show_title_bar()

    form.browser.webview.CoreWebView2InitializationCompleted += on_webview_ready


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

    api = WindowApi()
    window = webview.create_window(
        **options,
        background_color=_PAGE_BG[_system_dark() if dark is None else dark],
        text_select=True,  # pywebview disables selecting (and so copying) text by default
        js_api=api,
    )
    api._window = window
    if sys.platform == "win32":
        # runs in the GUI thread, after the window is created and before it is shown
        window.events.before_show += lambda: _use_page_as_title_bar(window, api)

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
