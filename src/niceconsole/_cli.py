"""Command line entry point.

Startup is optimized for speed: before the (slow) GUI modules are imported,
the kernel process is spawned and a tiny placeholder page is served and opened in
the native window or the browser, so that the kernel and the window start in
parallel with the import of NiceGUI.
"""

from __future__ import annotations

import argparse
import secrets
import socket
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import quote

_LOADING_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>niceconsole</title>
<link rel="icon" href="__ICON__">
<style>
  :root { color-scheme: __SCHEME__; }
  /* app-region: the native window has no title bar (see _window.py) */
  body { margin: 0; height: 100vh; display: flex; align-items: center; justify-content: center;
         app-region: drag; -webkit-app-region: drag;
         font: 14px ui-monospace, Consolas, monospace; color: #6e7781; background: Canvas;
         color: light-dark(#6e7781, #8b929e); background: light-dark(#f3f4f6, #1b1e24); }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #1a73e8;
         margin-right: 10px; animation: pulse 1s ease-in-out infinite; }
  @keyframes pulse { 50% { opacity: .3; } }
</style></head>
<body><div><span class="dot"></span>starting niceconsole&hellip;</div>
<script>
  const target = "__TARGET__", probe = "__PROBE__";
  (async function poll() {
    try { await fetch(probe, { mode: "no-cors", cache: "no-store" }); location.replace(target); }
    catch (e) { setTimeout(poll, 100); }
  })();
</script></body></html>
"""


class LoadingServer:
    """Serve a placeholder page that redirects to the console once it is up."""

    def __init__(self, target: str, probe: str, dark: bool | None = None) -> None:
        scheme = "light dark" if dark is None else "dark" if dark else "light"
        icon = Path(__file__).parent / "icons" / "niceconsole.svg"
        icon_url = "data:image/svg+xml," + quote(icon.read_text(encoding="utf-8"))
        body = (
            _LOADING_PAGE.replace("__TARGET__", target)
            .replace("__PROBE__", probe)
            .replace("__SCHEME__", scheme)
            .replace("__ICON__", icon_url)
            .encode()
        )
        header = (
            "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n"
        )
        self._response = header.encode() + body
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(8)
        self.url = f"http://127.0.0.1:{self._socket.getsockname()[1]}/"
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self._socket.accept()
            except OSError:
                return
            with conn:
                try:
                    conn.settimeout(2)
                    conn.recv(65536)
                    conn.sendall(self._response)
                except OSError:
                    pass

    def close(self) -> None:
        self._socket.close()

    def close_later(self, delay: float = 30) -> None:
        timer = threading.Timer(delay, self.close)
        timer.daemon = True
        timer.start()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


_MODES = {
    "native": "open the console in a native window",
    "browser": "open the console in the web browser",
    "nogui": "only start the server and print the URL",
}


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    from niceconsole._settings import settings_path

    parser = argparse.ArgumentParser(
        prog="niceconsole",
        description="A rich IPython console built with NiceGUI.",
        epilog="modes:\n"
        + "\n".join(f"  {mode:<10}{text}" for mode, text in _MODES.items())
        + "\n\nThe default mode, the theme, the font size and the layout are set in"
        "\nthe settings of the console (the gear button), which are saved in\n"
        f"{settings_path()}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "mode",
        nargs="?",
        default=None,
        choices=list(_MODES),
        help="where to show the console (default: from the settings, see below)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="port of the web server (default: a free port)",
    )
    parser.add_argument(
        "--python",
        default=None,
        help="Python executable of the kernel (needs ipykernel)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    from niceconsole._settings import load_settings

    settings = load_settings()
    mode = args.mode or settings.mode

    # 1. spawn the kernel first: it boots while everything else is imported
    from niceconsole._launcher import KernelProcess

    kernel = KernelProcess(python=args.python)
    kernel.start()

    # 2. open the window or the browser on a placeholder page, which waits for the server
    token = secrets.token_urlsafe(18)
    port = args.port or _free_port()
    url = f"http://127.0.0.1:{port}/?token={token}"
    loading: LoadingServer | None = None
    window: subprocess.Popen[bytes] | None = None
    if mode != "nogui":
        probe = f"http://127.0.0.1:{port}/favicon.ico"
        loading = LoadingServer(url, probe, dark=settings.dark)
        if mode == "native":
            from niceconsole._window import open_window

            # another host than the console's: going to the console then starts a
            # new renderer process of WebView2, which only then applies the setting
            # that lets the page replace the title bar (see _window.py)
            loading_url = loading.url.replace("127.0.0.1", "localhost", 1)
            window = open_window(loading_url, dark=settings.dark)
        else:
            import webbrowser

            webbrowser.open(loading.url)
    if window is None:
        print(f"niceconsole is running at {url}", file=sys.stderr, flush=True)

    # 3. import NiceGUI (slow) and serve the console
    try:
        from ._app import run_app

        run_app(
            kernel,
            port=port,
            token=token,
            window=window,
            on_started=loading.close_later if loading else None,
        )
        if window is not None and window.poll():
            print(
                f"niceconsole: the native window failed (exit code {window.returncode}),"
                " try 'niceconsole browser'",
                file=sys.stderr,
                flush=True,
            )
            raise SystemExit(1)
    except KeyboardInterrupt:
        print("Interrupted by user", file=sys.stderr, flush=True)
    finally:
        if window is not None:
            from niceconsole._window import close_window

            close_window(window)
        if loading is not None:
            loading.close()
        kernel.kill()
        kernel.cleanup()
