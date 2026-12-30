"""Integration tests with a real IPython kernel."""

from __future__ import annotations

import asyncio
import gc
import time
import warnings
from collections.abc import Awaitable, Callable

import pytest

from niceconsole._launcher import KernelProcess
from niceconsole._model import Cell, CellState
from niceconsole._session import _POLL_INTERVAL, ConsoleSession, KernelStatus

TIMEOUT = 60


async def wait_until(condition: Callable[[], object], timeout: float = TIMEOUT) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError
        await asyncio.sleep(0.02)


async def run(session: ConsoleSession, code: str) -> Cell:
    cell = session.execute(code)
    assert cell is not None
    await wait_until(lambda: cell.state.finished)
    return cell


def with_session(test: Callable[[ConsoleSession], Awaitable[None]]) -> None:
    async def main() -> None:
        kernel = KernelProcess()
        kernel.start()
        session = ConsoleSession(kernel)
        try:
            await session.start()
            await wait_until(lambda: session.ready)
            await test(session)
        finally:
            await session.shutdown()
            kernel.cleanup()
        assert not kernel.is_alive()

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # zmq on the Windows proactor loop
        asyncio.run(main())


def stream_text(cell: Cell) -> str:
    return "".join(o.visible_text for o in cell.outputs if o.kind == "stream")


def test_execution_and_outputs():
    async def test(session: ConsoleSession) -> None:
        assert "Python" in session.banner
        assert session.status == KernelStatus.IDLE

        cell = await run(session, "print('hello'); 1 + 1")
        assert cell.state == CellState.OK
        assert cell.execution_count == 1
        assert stream_text(cell) == "hello\n"
        assert cell.outputs[-1].kind == "execute_result"
        assert cell.outputs[-1].data["text/plain"] == "2"

        cell = await run(session, "for i in range(3):\n    print(f'{i}/3', end='\\r')\nprint('done')")
        assert stream_text(cell) == "done\n"

        cell = await run(session, "from IPython.display import HTML, display\ndisplay(HTML('<b>x</b>'))")
        assert cell.outputs[0].data["text/html"] == "<b>x</b>"

        cell = await run(session, "h = display('a', display_id=True)\nh.update('b')")
        assert cell.outputs[0].data["text/plain"] == "'b'"

        cell = await run(session, "1 / 0")
        assert cell.state == CellState.ERROR
        assert cell.outputs[-1].ename == "ZeroDivisionError"

        # stop_on_error: cells queued behind a failing one are aborted
        failing = session.execute("raise ValueError")
        skipped = session.execute("print('skipped')")
        assert failing is not None and skipped is not None
        await wait_until(lambda: skipped.state.finished)
        assert failing.state == CellState.ERROR
        assert skipped.state == CellState.ABORTED

        assert session.execute("   ") is None
        assert session.history[-1] == "print('skipped')"

    with_session(test)


def test_input_completion_and_inspection():
    async def test(session: ConsoleSession) -> None:
        cell = session.execute("name = input('name: ')\nprint('hi', name)")
        assert cell is not None
        await wait_until(lambda: cell.input_request is not None)
        assert cell.input_request is not None and cell.input_request.prompt == "name: "
        session.send_input(cell, "bob")
        await wait_until(lambda: cell.state.finished)
        assert stream_text(cell) == "name: bob\nhi bob\n"

        assert await session.is_complete("for i in range(3):") == ("incomplete", "    ")
        assert (await session.is_complete("x = 1"))[0] == "complete"

        result = await session.complete("import o", 8)
        assert result is not None
        assert "os" in [item["text"] for item in result["items"]]
        assert (result["start"], result["end"]) == (7, 8)

        bundle = await session.inspect("len(", 4)
        assert bundle is not None and "len" in bundle["text/plain"]

    with_session(test)


def test_interrupt_and_restart():
    async def test(session: ConsoleSession) -> None:
        for code in ("import time; time.sleep(30)", "while True: pass"):
            cell = session.execute(code)
            assert cell is not None
            await wait_until(lambda: cell.state == CellState.RUNNING)
            await asyncio.sleep(0.3)
            start = time.monotonic()
            await session.interrupt()
            await wait_until(lambda: cell.state.finished, timeout=10)
            assert time.monotonic() - start < 5
            assert cell.outputs[-1].ename == "KeyboardInterrupt"

        await run(session, "x = 1")
        running = session.execute("import time; time.sleep(30)")
        assert running is not None
        await wait_until(lambda: running.state == CellState.RUNNING)
        restart = asyncio.create_task(session.restart())
        await asyncio.sleep(0)
        # code entered during the restart runs in the new kernel
        after = session.execute("print(x)")
        await restart
        assert running.state == CellState.ABORTED
        assert after is not None
        await wait_until(lambda: after.state.finished)
        assert after.state == CellState.ERROR
        assert after.outputs[-1].ename == "NameError"
        assert after.execution_count == 1
        messages = [cell.code for cell in session.cells if cell.kind == "info"]
        assert messages == ["Restarting kernel..."]
        assert session.cells.index(running) < session.cells.index(after)

    with_session(test)


@pytest.mark.parametrize("command", ["exit", "quit()"])
def test_exit(command: str):
    async def test(session: ConsoleSession) -> None:
        exited = []
        session.subscribe(lambda event, payload: exited.append(event.value) if event.value == "exit" else None)
        await run(session, command)
        await wait_until(lambda: exited, timeout=10)

    with_session(test)


def test_shutdown_while_polls_time_out():
    """The channels must not be closed under a poll that is just waking up."""
    errors: list[dict] = []

    async def test(session: ConsoleSession) -> None:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _, context: errors.append(context))
        wait_for_exit = session._wait_for_exit

        async def wait_and_let_polls_expire(timeout: float) -> bool:
            exited = await wait_for_exit(timeout)
            # Block the loop until the polls are overdue. The future is due even
            # earlier, so shutdown() continues right before the polls wake up.
            future = loop.create_future()
            loop.call_at(0, future.set_result, None)
            time.sleep(_POLL_INTERVAL + 0.1)
            await future
            return exited

        await run(session, "1")  # the kernel has also answered the history request
        session._wait_for_exit = wait_and_let_polls_expire  # type: ignore[method-assign]
        await session.shutdown()
        await asyncio.sleep(0.1)
        gc.collect()  # unretrieved exceptions are reported on garbage collection

    with_session(test)
    assert errors == []
