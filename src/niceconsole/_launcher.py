"""Start and control an IPython kernel process.

This module deliberately avoids importing ``jupyter_client``: importing it takes
a noticeable amount of time, and the kernel should be spawned as early as
possible so that it boots while the GUI is still being imported.
"""

from __future__ import annotations

import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_PORT_NAMES = ("shell_port", "iopub_port", "stdin_port", "control_port", "hb_port")

# On Windows, ipykernel interrupts the kernel with ``_thread.interrupt_main()``,
# which does not wake up blocking calls such as ``time.sleep()``: the
# KeyboardInterrupt is only raised once they return. Raising a real SIGINT
# also signals the event those calls wait on, so they are interrupted at once.
# Otherwise this is what ``python -m ipykernel_launcher`` does.
_WINDOWS_KERNEL_CODE = """\
import signal, sys
if sys.path and sys.path[0] == "":
    del sys.path[0]
import ipykernel.parentpoller
def _interrupt_main():
    # SIG_DFL would terminate the process, SIG_IGN means "not interruptible now"
    if callable(signal.getsignal(signal.SIGINT)):
        signal.raise_signal(signal.SIGINT)
ipykernel.parentpoller.interrupt_main = _interrupt_main
from ipykernel import kernelapp
kernelapp.launch_new_instance()
"""


def _free_ports(n: int, ip: str) -> list[int]:
    """Find *n* free TCP ports on the given interface."""
    sockets: list[socket.socket] = []
    try:
        for _ in range(n):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind((ip, 0))
            sockets.append(sock)
        return [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()


def _kernel_supports_curve(python: str) -> bool:
    """Whether the kernel of *python* supports CurveZMQ transport encryption.

    Only the ipykernel of this interpreter is checked, without importing it.
    """
    if os.path.normcase(os.path.abspath(python)) != os.path.normcase(
        os.path.abspath(sys.executable)
    ):
        return False
    import importlib.util

    try:
        spec = importlib.util.find_spec("ipykernel")
        if spec is None or spec.origin is None:
            return False
        source = (Path(spec.origin).parent / "kernelspec.py").read_text(
            encoding="utf-8"
        )
    except (ImportError, OSError, ValueError):
        return False
    return "supported_encryption" in source


def _curve_keypair() -> tuple[str, str] | None:
    try:
        import zmq

        if not zmq.has("curve"):
            return None
        public, secret = zmq.curve_keypair()
    except Exception:
        return None
    return public.decode("ascii"), secret.decode("ascii")


def write_connection_file(
    ip: str = "127.0.0.1", *, encrypt: bool = False
) -> tuple[Path, dict[str, Any]]:
    """Write a new connection file and return its path and content."""
    info: dict[str, Any] = dict(zip(_PORT_NAMES, _free_ports(len(_PORT_NAMES), ip)))
    info.update(
        ip=ip,
        key=secrets.token_hex(16),
        transport="tcp",
        signature_scheme="hmac-sha256",
        kernel_name="",
    )
    if encrypt and (keys := _curve_keypair()) is not None:
        info["curve_publickey"], info["curve_secretkey"] = keys
    fd, path = tempfile.mkstemp(prefix="niceconsole-kernel-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(info, f, indent=1)
    if sys.platform != "win32":
        os.chmod(path, 0o600)
    return Path(path), info


class KernelProcess:
    """An IPython kernel running in a subprocess.

    The kernel keeps its connection file (and therefore its ports) across
    restarts, so a connected client does not have to reconnect.
    """

    def __init__(
        self,
        python: str | None = None,
        *,
        cwd: str | None = None,
        extra_args: list[str] | None = None,
    ) -> None:
        self.python = python or sys.executable
        self.cwd = cwd
        self.extra_args = list(extra_args or [])
        self.connection_file: Path | None = None
        self.connection_info: dict[str, Any] = {}
        self._proc: subprocess.Popen | None = None
        self._interrupt_event: int | None = None
        self._parent_handle: int | None = None

    def start(self) -> None:
        """Spawn the kernel process (non-blocking)."""
        if self.connection_file is None:
            self.connection_file, self.connection_info = write_connection_file(
                encrypt=_kernel_supports_curve(self.python)
            )
        launch = (
            ["-c", _WINDOWS_KERNEL_CODE]
            if sys.platform == "win32"
            else ["-m", "ipykernel_launcher"]
        )
        cmd = [
            self.python,
            "-Xfrozen_modules=off",
            *launch,
            "-f",
            str(self.connection_file),
            *self.extra_args,
        ]
        env = os.environ.copy()
        kwargs: dict[str, Any] = {"stdin": subprocess.PIPE, "env": env, "cwd": self.cwd}
        if sys.platform == "win32":
            kwargs.update(self._windows_popen_kwargs(env))
        else:
            # a new session lets us interrupt the whole process group
            kwargs["start_new_session"] = True
            env["JPY_PARENT_PID"] = str(os.getpid())
        self._proc = subprocess.Popen(cmd, **kwargs)
        assert self._proc.stdin is not None
        self._proc.stdin.close()

    def _windows_popen_kwargs(self, env: dict[str, str]) -> dict[str, Any]:
        import _winapi

        if self._interrupt_event is None:
            self._interrupt_event = _create_interrupt_event()
        env["JPY_INTERRUPT_EVENT"] = str(self._interrupt_event)
        env["IPY_INTERRUPT_EVENT"] = env["JPY_INTERRUPT_EVENT"]
        # an inheritable handle of this process, so that the kernel exits with us
        if self._parent_handle is None:
            pid = _winapi.GetCurrentProcess()
            self._parent_handle = _winapi.DuplicateHandle(
                pid, pid, pid, 0, True, _winapi.DUPLICATE_SAME_ACCESS
            )
        env["JPY_PARENT_PID"] = str(int(self._parent_handle))
        kwargs: dict[str, Any] = {
            "close_fds": False
        }  # the handles above must be inherited
        if sys.executable.lower().endswith("pythonw.exe"):
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
            kwargs["stdout"] = kwargs["stderr"] = subprocess.DEVNULL
        return kwargs

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def interrupt(self) -> None:
        """Send a keyboard interrupt to the kernel."""
        if not self.is_alive():
            return
        assert self._proc is not None
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.kernel32.SetEvent(self._interrupt_event)  # type: ignore[attr-defined]
        else:
            try:
                os.killpg(os.getpgid(self._proc.pid), signal.SIGINT)
            except OSError:
                self._proc.send_signal(signal.SIGINT)

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for the process to exit. Return True if it exited."""
        if self._proc is None:
            return True
        try:
            self._proc.wait(timeout)
        except subprocess.TimeoutExpired:
            return False
        return True

    def kill(self) -> None:
        """Kill the kernel process immediately."""
        if not self.is_alive():
            return
        assert self._proc is not None
        if sys.platform != "win32":
            try:
                os.killpg(os.getpgid(self._proc.pid), signal.SIGKILL)
            except OSError:
                self._proc.kill()
        else:
            self._proc.kill()
        self.wait(5)

    def cleanup(self) -> None:
        """Remove the connection file and release OS resources."""
        if self.connection_file is not None:
            try:
                self.connection_file.unlink()
            except OSError:
                pass
            self.connection_file = None
        if sys.platform == "win32":
            import _winapi

            for handle in (self._interrupt_event, self._parent_handle):
                if handle is not None:
                    _winapi.CloseHandle(handle)
            self._interrupt_event = self._parent_handle = None


def _create_interrupt_event() -> int:
    """Create an inheritable Win32 event used to interrupt the kernel.

    The kernel listens to this event (see ``ipykernel.parentpoller``).
    """
    import ctypes

    class SECURITY_ATTRIBUTES(ctypes.Structure):  # noqa: N801
        _fields_ = [
            ("nLength", ctypes.c_int),
            ("lpSecurityDescriptor", ctypes.c_void_p),
            ("bInheritHandle", ctypes.c_int),
        ]

    sa = SECURITY_ATTRIBUTES()
    sa.nLength = ctypes.sizeof(SECURITY_ATTRIBUTES)
    sa.lpSecurityDescriptor = 0
    sa.bInheritHandle = 1
    return ctypes.windll.kernel32.CreateEventA(ctypes.pointer(sa), False, False, "")  # type: ignore[attr-defined]
