"""Command line entry point.

Startup is optimized for speed: before the (slow) GUI modules are imported,
the kernel process is spawned and, in browser mode, a tiny placeholder page is
served and opened, so that the kernel and the browser start in parallel with
the import of NiceGUI.
"""

from __future__ import annotations

import argparse
import secrets
import socket
import sys
import threading

_LOADING_PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>niceconsole</title>
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; height: 100vh; display: flex; align-items: center; justify-content: center;
         font: 14px ui-monospace, Consolas, monospace; color: #6e7781; background: Canvas; }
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

    def __init__(self, target: str, probe: str) -> None:
        body = (
            _LOADING_PAGE.replace("__TARGET__", target)
            .replace("__PROBE__", probe)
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
    "browser": "open the console in the web browser (default)",
    "native": "open the console in a native window (requires pywebview)",
    "nogui": "only start the server and print the URL",
}


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="niceconsole",
        description="A rich IPython console in the browser.",
        epilog="modes:\n"
        + "\n".join(f"  {mode:<10}{text}" for mode, text in _MODES.items()),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "mode",
        nargs="?",
        default="browser",
        choices=list(_MODES),
        help="where to show the console (see below)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="port of the web server (default: a free port)",
    )
    theme = parser.add_mutually_exclusive_group()
    theme.add_argument(
        "--dark",
        dest="dark",
        action="store_const",
        const=True,
        help="use the dark theme",
    )
    theme.add_argument(
        "--light",
        dest="dark",
        action="store_const",
        const=False,
        help="use the light theme",
    )
    parser.add_argument(
        "--python",
        default=None,
        help="Python executable of the kernel (needs ipykernel)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)

    # 1. spawn the kernel first: it boots while everything else is imported
    from niceconsole._launcher import KernelProcess

    kernel = KernelProcess(python=args.python)
    kernel.start()

    # 2. open the browser on a placeholder page, which waits for the server
    token = secrets.token_urlsafe(18)
    port = args.port or _free_port()
    url = f"http://127.0.0.1:{port}/?token={token}"
    native = args.mode == "native"
    loading: LoadingServer | None = None
    if args.mode == "browser":
        import webbrowser

        loading = LoadingServer(url, f"http://127.0.0.1:{port}/favicon.ico")
        webbrowser.open(loading.url)
    if not native:
        print(f"niceconsole is running at {url}", file=sys.stderr, flush=True)

    # 3. import NiceGUI (slow) and serve the console
    try:
        from ._app import run_app

        run_app(
            kernel,
            port=port,
            token=token,
            native=native,
            dark=args.dark,
            on_started=loading.close_later if loading else None,
        )
    except KeyboardInterrupt:
        print("Interrupted by user", file=sys.stderr, flush=True)
    finally:
        if loading is not None:
            loading.close()
        kernel.kill()
        kernel.cleanup()
