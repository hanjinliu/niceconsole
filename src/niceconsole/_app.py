"""The NiceGUI application."""

from __future__ import annotations

import asyncio
import secrets
import subprocess
import threading
import warnings
from collections.abc import Callable
from pathlib import Path

from fastapi import Request
from nicegui import app, ui

from ._launcher import KernelProcess
from ._session import ConsoleSession
from ._settings import load_settings
from ._views import ConsoleView

_CSS = Path(__file__).parent / "css" / "console.css"
# classic scripts in the head of every page
_HEAD_JS = [Path(__file__).parent / "js" / name for name in ("copy.js", "window.js")]
# the native window uses the same icon, rendered to icons/niceconsole.ico and .png
_FAVICON = Path(__file__).parent / "icons" / "niceconsole.svg"


def run_app(
    kernel: KernelProcess,
    *,
    port: int,
    token: str,
    window: subprocess.Popen[bytes] | None = None,
    title: str = "niceconsole",
    on_started: Callable[[], None] | None = None,
) -> None:
    """Serve the console until the app is closed (blocking).

    If the process of a native window is given, closing the window ends the app.
    """
    # zmq works with the proactor event loop on Windows through a selector thread
    warnings.filterwarnings(
        "ignore", message="Proactor event loop does not implement add_reader"
    )

    session = ConsoleSession(kernel)
    cookie_name = f"niceconsole-token-{port}"
    exiting = False

    def request_exit() -> None:
        nonlocal exiting
        if exiting:
            return
        exiting = True
        # give the clients a moment to receive the notification
        asyncio.get_running_loop().call_later(0.5, app.shutdown)

    async def startup() -> None:
        await session.start()
        if on_started is not None:
            on_started()
        if window is not None:
            # a daemon thread (unlike asyncio.to_thread) does not hold up the exit
            loop = asyncio.get_running_loop()
            threading.Thread(
                target=_shutdown_when_closed, args=(window, loop), daemon=True
            ).start()

    app.on_startup(startup)
    app.on_shutdown(session.shutdown)
    ui.add_css(_CSS, shared=True)
    for script in _HEAD_JS:
        ui.add_head_html(
            f"<script>{script.read_text(encoding='utf-8')}</script>", shared=True
        )

    @ui.page("/")
    def index(request: Request) -> None:
        given = (
            request.query_params.get("token") or request.cookies.get(cookie_name) or ""
        )
        if not secrets.compare_digest(given, token):
            ui.label(
                "Unauthorized. Open the URL printed by niceconsole in the terminal."
            )
            return
        # remember the token, and remove it from the address bar
        ui.add_head_html(
            f'<script>document.cookie = "{cookie_name}={token}; path=/; SameSite=Strict";'
            'history.replaceState(null, "", location.pathname);</script>'
        )
        # read on every page load, so that a new page follows the current settings
        ConsoleView(session, settings=load_settings(), on_exit=request_exit)

    ui.run(
        host="127.0.0.1",
        port=port,
        title=title,
        favicon=_FAVICON.read_text(encoding="utf-8"),
        dark=load_settings().dark,
        reload=False,
        show=False,
        tailwind=False,
        binding_refresh_interval=None,
        show_welcome_message=False,
        reconnect_timeout=10.0,
        # at shutdown, uvicorn waits for the connections to close before it runs the
        # shutdown handlers; on Windows, the connection of a closed window sometimes
        # never does (nicegui#5443)
        timeout_graceful_shutdown=2,
    )


def _shutdown_when_closed(
    window: subprocess.Popen[bytes], loop: asyncio.AbstractEventLoop
) -> None:
    """End the app once the native window is closed (runs in a daemon thread)."""
    window.wait()
    try:
        loop.call_soon_threadsafe(app.shutdown)
    except RuntimeError:  # the loop is closed: the app has ended already
        pass
