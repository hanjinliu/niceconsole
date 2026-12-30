"""The console session: talks to the kernel and maintains the model.

This module does not depend on NiceGUI, so it can be tested on its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import logging
import queue
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import TYPE_CHECKING, Any

from ._model import Cell, CellEvent, CellState, InputRequest, Output

if TYPE_CHECKING:
    from jupyter_client.asynchronous import AsyncKernelClient

    from ._launcher import KernelProcess

logger = logging.getLogger(__name__)

HISTORY_LENGTH = 1000
_POLL_INTERVAL = 0.5  # seconds


class KernelStatus(str, Enum):
    STARTING = "starting"
    IDLE = "idle"
    BUSY = "busy"
    RESTARTING = "restarting"
    DEAD = "dead"


class SessionEvent(str, Enum):
    CELL_ADDED = "cell_added"  # payload: Cell
    CELLS_CLEARED = "cells_cleared"  # payload: None
    STATUS = "status"  # payload: KernelStatus
    BANNER = "banner"  # payload: str
    HISTORY = "history"  # payload: list[str], the whole history
    HISTORY_ADDED = "history_added"  # payload: str
    SET_NEXT_INPUT = "set_next_input"  # payload: str
    EXIT = "exit"  # payload: None, the kernel asked the frontend to close


SessionListener = Callable[[SessionEvent, Any], None]


class ConsoleSession:
    """A single kernel shared by all views of the console."""

    def __init__(self, kernel: KernelProcess) -> None:
        self.kernel = kernel
        self.client: AsyncKernelClient | None = None
        self.cells: list[Cell] = []
        self.history: list[str] = []
        self.banner = ""
        self.language_info: dict[str, Any] = {}
        self.status = KernelStatus.STARTING
        self._listeners: list[SessionListener] = []
        self._reply_handlers: dict[str, Callable[[dict], None]] = {}
        self._cells_by_msg: dict[str, Cell] = {}
        self._displays: dict[str, list[tuple[Cell, Output]]] = {}
        self._waiting: list[Cell] = []  # not yet sent, because the kernel is not ready
        self._pending: list[Cell] = []  # sent, but not finished yet
        self._replied: dict[
            Cell, tuple[CellState, int | None]
        ] = {}  # waiting for "idle"
        self._idle: set[Cell] = set()  # "idle" seen before the reply
        self._tasks: set[asyncio.Task] = set()
        self._ready = False
        self._restarting = False
        self._closing = False
        self._exit_requested = False
        self._iopub_seen = False
        self._transformer: Any = None

    # --- events ---------------------------------------------------------------
    def subscribe(self, listener: SessionListener) -> None:
        self._listeners.append(listener)

    def unsubscribe(self, listener: SessionListener) -> None:
        with contextlib.suppress(ValueError):
            self._listeners.remove(listener)

    def _emit(self, event: SessionEvent, payload: Any = None) -> None:
        for listener in list(self._listeners):
            try:
                listener(event, payload)
            except Exception:
                logger.exception("Error in session listener")

    def _spawn(self, coro: Any) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    @property
    def ready(self) -> bool:
        return self._ready

    # --- lifecycle --------------------------------------------------------------
    async def start(self) -> None:
        """Connect to the (already spawned) kernel in the background."""
        self._spawn(self._connect())

    async def _connect(self) -> None:
        try:
            # importing jupyter_client is slow, so keep it off the event loop
            module = await asyncio.to_thread(
                importlib.import_module, "jupyter_client.asynchronous"
            )
            client = module.AsyncKernelClient()
            client.load_connection_info(self.kernel.connection_info)
            client.start_channels()
            self.client = client
            for loop in (self._iopub_loop, self._shell_loop, self._stdin_loop):
                self._spawn(loop())
            await self._wait_until_ready()
        except Exception:
            logger.exception("Failed to connect to the kernel")
            self._set_status(KernelStatus.DEAD)
            return
        self._spawn(self._monitor_loop())
        self._spawn(self._load_history())
        self._spawn(asyncio.to_thread(self._warm_up))

    async def _wait_until_ready(self, timeout: float = 120) -> None:
        """Wait until the kernel replies to ``kernel_info`` and IOPub is connected."""
        assert self.client is not None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        self._iopub_seen = False
        while True:
            if not self.kernel.is_alive():
                raise RuntimeError("The kernel died during startup")
            if loop.time() > deadline:
                raise TimeoutError("The kernel did not respond")
            reply = await self._request(self.client.kernel_info, timeout=1)
            if reply is not None and self._iopub_seen:
                break
        content = reply["content"]
        self.language_info = content.get("language_info", {})
        self.banner = content.get("banner", "")
        self._emit(SessionEvent.BANNER, self.banner)
        self._ready = True
        for cell in self._waiting:
            self._send_execute(cell)
        self._waiting.clear()
        self._update_status()

    async def _load_history(self) -> None:
        assert self.client is not None
        client = self.client
        reply = await self._request(
            lambda: client.history(
                raw=True, output=False, hist_access_type="tail", n=HISTORY_LENGTH
            ),
            timeout=10,
        )
        if reply is None:
            return
        entries = [
            entry[2]
            for entry in reply["content"].get("history", [])
            if entry[2].strip()
        ]
        history: list[str] = []
        for code in entries + self.history:  # self.history: executed while loading
            if not history or history[-1] != code:
                history.append(code)
        self.history = history[-HISTORY_LENGTH:]
        self._emit(SessionEvent.HISTORY, self.history)

    def _warm_up(self) -> None:
        from ._highlight import warm_up

        self._get_transformer()
        warm_up()

    async def shutdown(self) -> None:
        """Shut down the kernel and stop all background tasks."""
        self._closing = True
        client = self.client
        if client is not None and self.kernel.is_alive():
            with contextlib.suppress(Exception):
                client.shutdown()
                await self._wait_for_exit(1.0)
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            # A poll that is just waking up would access the closed socket, so let
            # the message loops end before closing the channels.
            await asyncio.wait(tasks, timeout=1.0)
        if client is not None:
            with contextlib.suppress(Exception):
                client.stop_channels()
        self.kernel.kill()
        self.kernel.cleanup()

    async def _wait_for_exit(self, timeout: float) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while self.kernel.is_alive():
            if loop.time() > deadline:
                return False
            await asyncio.sleep(0.05)
        return True

    async def restart(self, message: str = "Restarting kernel...") -> None:
        """Restart the kernel, keeping the console contents.

        Code that is running or queued is aborted; code entered during the
        restart runs in the new kernel.
        """
        if self._restarting or self._closing:
            return
        self._restarting = True
        self._ready = False
        self._exit_requested = False
        self._abort_pending()
        self.add_info(message)
        self._update_status()
        try:
            client = self.client
            if client is not None and self.kernel.is_alive():
                with contextlib.suppress(Exception):
                    client.shutdown(restart=True)
                await self._wait_for_exit(2.0)
            self.kernel.kill()
            self._reply_handlers.clear()
            self.kernel.start()
            if client is not None:
                await self._wait_until_ready()
        except Exception:
            logger.exception("Failed to restart the kernel")
            self._restarting = False
            self._set_status(KernelStatus.DEAD)
            return
        self._restarting = False
        self._update_status()

    async def interrupt(self) -> None:
        """Interrupt the running execution."""
        if self.kernel.is_alive():
            self.kernel.interrupt()

    def _abort_pending(self) -> None:
        for cell in self._pending + self._waiting:
            if cell.input_request is not None:
                cell.set_input_request(None)
            cell.set_state(CellState.ABORTED)
        self._pending.clear()
        self._waiting.clear()
        self._replied.clear()
        self._idle.clear()
        self._reply_handlers.clear()

    async def _monitor_loop(self) -> None:
        """Detect a dead kernel and restart it."""
        while not self._closing:
            await asyncio.sleep(1.0)
            if self._restarting or self._closing or self.kernel.is_alive():
                continue
            if self._exit_requested:
                self._ready = False
                self._abort_pending()
                self._set_status(KernelStatus.DEAD)
                return
            await self.restart("Kernel died, restarting...")

    # --- requests ----------------------------------------------------------------
    async def _request(
        self, send: Callable[[], str], timeout: float | None = None
    ) -> dict | None:
        """Send a request on the shell channel and wait for its reply."""
        future: asyncio.Future[dict] = asyncio.get_running_loop().create_future()
        msg_id = send()
        self._reply_handlers[msg_id] = lambda msg: (
            None if future.done() else future.set_result(msg)
        )
        try:
            return await asyncio.wait_for(future, timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self._reply_handlers.pop(msg_id, None)

    def _can_request(self) -> bool:
        # The kernel handles shell requests one by one, so a request sent while
        # code is running would only be answered after the execution.
        return (
            self.client is not None and self._ready and self.status == KernelStatus.IDLE
        )

    async def complete(self, code: str, cursor: int) -> dict[str, Any] | None:
        """Ask the kernel for completions at *cursor* (in code points)."""
        if not self._can_request():
            return None
        client = self.client
        assert client is not None
        reply = await self._request(lambda: client.complete(code, cursor), timeout=10)
        if reply is None or reply["content"].get("status") != "ok":
            return None
        content = reply["content"]
        matches: list[str] = list(content.get("matches", []))
        experimental = content.get("metadata", {}).get("_jupyter_types_experimental")
        types: dict[str, dict[str, Any]] = {}
        if isinstance(experimental, list):
            for item in experimental:
                types.setdefault(item.get("text", ""), item)
        items = []
        seen: set[str] = set()
        for match in matches:
            if match in seen:
                continue
            seen.add(match)
            info = types.get(match, {})
            items.append(
                {
                    "text": match,
                    "type": info.get("type", ""),
                    "signature": info.get("signature", ""),
                }
            )
        return {
            "items": items,
            "start": content.get("cursor_start", cursor),
            "end": content.get("cursor_end", cursor),
        }

    async def inspect(
        self, code: str, cursor: int, detail_level: int = 0
    ) -> dict[str, Any] | None:
        """Ask the kernel for the documentation of the object at *cursor*."""
        if not self._can_request():
            return None
        client = self.client
        assert client is not None
        reply = await self._request(
            lambda: client.inspect(code, cursor, detail_level), timeout=10
        )
        if reply is None:
            return None
        content = reply["content"]
        if content.get("status") != "ok" or not content.get("found"):
            return None
        return content.get("data", {})

    def _get_transformer(self) -> Any:
        if self._transformer is None:
            from IPython.core.inputtransformer2 import TransformerManager

            self._transformer = TransformerManager()
        return self._transformer

    async def is_complete(self, code: str) -> tuple[str, str]:
        """Check if *code* is a complete statement.

        This is evaluated locally (with IPython's transformer, like the kernel
        does), so that it also works while the kernel is busy.
        Returns the status ("complete", "incomplete" or "invalid") and the
        indentation of the next line.
        """
        if self._transformer is None:
            await asyncio.to_thread(self._get_transformer)
        try:
            status, indent = self._transformer.check_complete(code)
        except Exception:
            return "complete", ""
        return status, " " * (indent or 0)

    # --- execution ----------------------------------------------------------------
    def execute(self, code: str) -> Cell | None:
        """Queue *code* for execution and return the new cell."""
        if not code.strip():
            return None
        cell = Cell(code)
        self.cells.append(cell)
        self._add_history(code)
        self._emit(SessionEvent.CELL_ADDED, cell)
        if self._ready:
            self._send_execute(cell)
        else:
            self._waiting.append(cell)
        self._update_status()
        return cell

    def _send_execute(self, cell: Cell) -> None:
        assert self.client is not None
        msg_id = self.client.execute(cell.code, allow_stdin=True, stop_on_error=True)
        cell.msg_id = msg_id
        self._cells_by_msg[msg_id] = cell
        self._pending.append(cell)
        self._reply_handlers[msg_id] = lambda msg: self._on_execute_reply(cell, msg)

    def _on_execute_reply(self, cell: Cell, msg: dict) -> None:
        self._reply_handlers.pop(msg["parent_header"].get("msg_id", ""), None)
        content = msg["content"]
        state = {
            "ok": CellState.OK,
            "error": CellState.ERROR,
            "aborted": CellState.ABORTED,
        }.get(content.get("status", "ok"), CellState.OK)
        for payload in content.get("payload") or []:
            self._handle_payload(cell, payload)
        if cell.input_request is not None:
            cell.set_input_request(None)
        # The reply can overtake outputs on the iopub channel: the cell is
        # finished when the kernel also reported "idle" for it there.
        self._replied[cell] = (state, content.get("execution_count"))
        if state == CellState.ABORTED or cell in self._idle:
            self._finish(cell)
        else:  # in case the idle message is lost
            asyncio.get_running_loop().call_later(2.0, self._finish, cell)

    def _finish(self, cell: Cell) -> None:
        if cell not in self._replied:
            return
        state, execution_count = self._replied.pop(cell)
        self._idle.discard(cell)
        cell.set_state(state, execution_count)
        with contextlib.suppress(ValueError):
            self._pending.remove(cell)
        self._update_status()

    def _handle_payload(self, cell: Cell, payload: dict) -> None:
        source = payload.get("source")
        if source == "page":
            cell.add_output(
                Output(
                    "display_data",
                    data=payload.get("data", {}),
                    metadata={"pager": True},
                )
            )
        elif source == "set_next_input":
            self._emit(SessionEvent.SET_NEXT_INPUT, payload.get("text", ""))
        elif source == "ask_exit" and not payload.get("keepkernel", False):
            self._exit_requested = True
            self._emit(SessionEvent.EXIT)

    def send_input(self, cell: Cell, value: str) -> None:
        """Answer the pending ``input()`` request of *cell*."""
        request = cell.input_request
        if request is None or self.client is None:
            return
        cell.set_input_request(None)
        echo = "·" * 8 if request.password else value
        cell.append_stream("stdout", f"{request.prompt}{echo}\n")
        self.client.input(value)

    def clear(self) -> None:
        """Remove all finished cells from the console."""
        self.cells = [cell for cell in self.cells if not cell.state.finished]
        alive = set(self.cells)
        self._cells_by_msg = {
            msg_id: cell for msg_id, cell in self._cells_by_msg.items() if cell in alive
        }
        self._displays = {
            key: [(cell, out) for cell, out in entries if cell in alive]
            for key, entries in self._displays.items()
        }
        self._emit(SessionEvent.CELLS_CLEARED)

    def add_info(self, message: str) -> Cell:
        cell = Cell(message, kind="info")
        self.cells.append(cell)
        self._emit(SessionEvent.CELL_ADDED, cell)
        return cell

    def _add_history(self, code: str) -> None:
        if self.history and self.history[-1] == code:
            return
        self.history.append(code)
        del self.history[:-HISTORY_LENGTH]
        self._emit(SessionEvent.HISTORY_ADDED, code)

    def _set_status(self, status: KernelStatus) -> None:
        if status != self.status:
            self.status = status
            self._emit(SessionEvent.STATUS, status)

    def _update_status(self) -> None:
        if self._restarting:
            status = KernelStatus.RESTARTING
        elif not self._ready:
            status = (
                KernelStatus.DEAD
                if self.status == KernelStatus.DEAD
                else KernelStatus.STARTING
            )
        elif self._pending or self._waiting:
            status = KernelStatus.BUSY
        else:
            status = KernelStatus.IDLE
        self._set_status(status)

    # --- message loops ---------------------------------------------------------------
    @staticmethod
    async def _receive(get: Callable[..., Awaitable[dict]]) -> dict:
        """Receive the next message of a channel.

        ZeroMQ signals new messages edge-triggered, and on Windows (where
        asyncio needs a selector thread for that) a wake-up can be missed. A
        message would then wait until the next one arrives, so look again
        regularly instead of waiting forever.
        """
        while True:
            try:
                return await get(timeout=_POLL_INTERVAL)
            except queue.Empty:
                pass

    async def _shell_loop(self) -> None:
        assert self.client is not None
        while True:
            msg = await self._receive(self.client.get_shell_msg)
            handler = self._reply_handlers.get(msg["parent_header"].get("msg_id", ""))
            if handler is not None:
                try:
                    handler(msg)
                except Exception:
                    logger.exception("Error handling %s", msg.get("msg_type"))

    async def _iopub_loop(self) -> None:
        assert self.client is not None
        while True:
            msg = await self._receive(self.client.get_iopub_msg)
            self._iopub_seen = True
            try:
                self._handle_iopub(msg)
            except Exception:
                logger.exception("Error handling %s", msg.get("msg_type"))

    async def _stdin_loop(self) -> None:
        assert self.client is not None
        while True:
            msg = await self._receive(self.client.get_stdin_msg)
            if msg["msg_type"] != "input_request":
                continue
            cell = self._cells_by_msg.get(msg["parent_header"].get("msg_id", ""))
            if cell is None and self._pending:
                cell = self._pending[0]
            if cell is None:
                continue
            content = msg["content"]
            cell.set_input_request(
                InputRequest(content.get("prompt", ""), bool(content.get("password")))
            )

    def _handle_iopub(self, msg: dict) -> None:
        msg_type = msg["msg_type"]
        content = msg["content"]
        cell = self._cells_by_msg.get(msg["parent_header"].get("msg_id", ""))
        if cell is None:
            return
        if msg_type == "execute_input":
            if cell.state == CellState.QUEUED:
                cell.set_state(CellState.RUNNING, content.get("execution_count"))
        elif msg_type == "stream":
            cell.append_stream(content.get("name", "stdout"), content.get("text", ""))
        elif msg_type in ("display_data", "execute_result"):
            display_id = (content.get("transient") or {}).get("display_id")
            output = Output(
                msg_type,
                data=content.get("data", {}),
                metadata=content.get("metadata", {}),
                execution_count=content.get("execution_count"),
                display_id=display_id,
            )
            cell.add_output(output)
            if display_id:
                self._displays.setdefault(display_id, []).append((cell, output))
        elif msg_type == "update_display_data":
            display_id = (content.get("transient") or {}).get("display_id")
            for target_cell, output in self._displays.get(display_id, []):
                if output in target_cell.outputs:
                    output.data = content.get("data", {})
                    output.metadata = content.get("metadata", {})
                    target_cell.emit(CellEvent.OUTPUT_CHANGED, output)
        elif msg_type == "error":
            cell.add_output(
                Output(
                    "error",
                    ename=content.get("ename", ""),
                    evalue=content.get("evalue", ""),
                    traceback=content.get("traceback", []),
                )
            )
        elif msg_type == "clear_output":
            cell.clear_outputs(wait=bool(content.get("wait", False)))
        elif msg_type == "status" and content.get("execution_state") == "idle":
            if cell in self._replied:
                self._finish(cell)
            else:
                self._idle.add(cell)
