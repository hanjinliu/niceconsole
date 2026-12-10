"""UI-independent model of the console: cells and their outputs.

The model is shared by all browser tabs showing the console. Views subscribe
to a cell and are notified of every change via plain callbacks.
"""

from __future__ import annotations

import itertools
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal

logger = logging.getLogger(__name__)

# a single stream output stops growing beyond this many characters
MAX_STREAM_CHARS = 2_000_000
TRUNCATION_NOTICE = "\n[... output truncated ...]\n"


class CellState(str, Enum):
    QUEUED = "queued"  # sent to (or waiting for) the kernel
    RUNNING = "running"  # the kernel has started executing it
    OK = "ok"
    ERROR = "error"
    ABORTED = "aborted"

    @property
    def finished(self) -> bool:
        return self not in (CellState.QUEUED, CellState.RUNNING)


class OutputMode(str, Enum):
    """How the outputs of a cell are shown."""

    NORMAL = "normal"  # up to a maximum height, scrolled beyond it
    COMPACT = "compact"  # a few lines, scrolled beyond them
    HIDDEN = "hidden"


class CellEvent(str, Enum):
    OUTPUT_ADDED = "output_added"  # payload: Output
    OUTPUT_CHANGED = "output_changed"  # payload: Output
    OUTPUTS_CLEARED = "outputs_cleared"  # payload: None
    OUTPUT_MODE = "output_mode"  # payload: OutputMode
    STATE = "state"  # payload: None
    INPUT = "input"  # payload: InputRequest | None


OutputKind = Literal["stream", "display_data", "execute_result", "error"]


@dataclass(eq=False)
class Output:
    """One output of a cell, similar to an nbformat output."""

    kind: OutputKind
    name: str = ""  # stream name (stdout / stderr)
    text: str = ""  # stream text, with carriage returns already applied
    data: dict[str, Any] = field(default_factory=dict)  # mime bundle
    metadata: dict[str, Any] = field(default_factory=dict)
    execution_count: int | None = None
    ename: str = ""
    evalue: str = ""
    traceback: list[str] = field(default_factory=list)
    display_id: str | None = None
    truncated: bool = False

    @property
    def visible_text(self) -> str:
        """Stream text as it should be displayed."""
        return self.text[:-1] if self.text.endswith("\r") else self.text

    def append_text(self, new: str) -> None:
        if self.truncated:
            return
        self.text = append_stream_text(self.text, new)
        if len(self.text) > MAX_STREAM_CHARS:
            cut = self.text.rfind("\n", 0, MAX_STREAM_CHARS) + 1 or MAX_STREAM_CHARS
            self.text = self.text[:cut] + TRUNCATION_NOTICE
            self.truncated = True


@dataclass
class InputRequest:
    prompt: str
    password: bool = False


CellListener = Callable[[CellEvent, Any], None]
_cell_ids = itertools.count(1)


class Cell:
    """A code cell (or an informational message) in the console."""

    def __init__(self, code: str, *, kind: Literal["code", "info"] = "code") -> None:
        self.id = next(_cell_ids)
        self.code = code
        self.kind = kind
        self.state = CellState.QUEUED if kind == "code" else CellState.OK
        self.execution_count: int | None = None
        self.outputs: list[Output] = []
        self.input_request: InputRequest | None = None
        self.msg_id: str | None = None
        self._clear_on_next_output = False
        self.output_mode = OutputMode.NORMAL
        self._shown_mode = OutputMode.NORMAL  # restored when hidden outputs are shown
        self._code_html: str | None = None
        self._listeners: list[CellListener] = []

    def __repr__(self) -> str:
        return f"Cell(id={self.id}, state={self.state.value}, code={self.code[:30]!r})"

    # --- subscription -------------------------------------------------------
    def subscribe(self, listener: CellListener) -> None:
        self._listeners.append(listener)

    def unsubscribe(self, listener: CellListener) -> None:
        try:
            self._listeners.remove(listener)
        except ValueError:
            pass

    def emit(self, event: CellEvent, payload: Any = None) -> None:
        for listener in list(self._listeners):
            try:
                listener(event, payload)
            except Exception:
                logger.exception("Error in cell listener")

    # --- mutations ----------------------------------------------------------
    @property
    def code_html(self) -> str:
        """The syntax-highlighted code (computed once)."""
        if self._code_html is None:
            from ._highlight import highlight_python

            self._code_html = highlight_python(self.code)
        return self._code_html

    def set_state(self, state: CellState, execution_count: int | None = None) -> None:
        if execution_count is not None:
            self.execution_count = execution_count
        self.state = state
        self.emit(CellEvent.STATE)

    def _before_output(self) -> None:
        if self._clear_on_next_output:
            self._clear_on_next_output = False
            self.clear_outputs()

    def append_stream(self, name: str, text: str) -> None:
        self._before_output()
        last = self.outputs[-1] if self.outputs else None
        if last is not None and last.kind == "stream" and last.name == name:
            last.append_text(text)
            self.emit(CellEvent.OUTPUT_CHANGED, last)
        else:
            output = Output("stream", name=name)
            output.append_text(text)
            self.outputs.append(output)
            self.emit(CellEvent.OUTPUT_ADDED, output)

    def add_output(self, output: Output) -> None:
        self._before_output()
        self.outputs.append(output)
        self.emit(CellEvent.OUTPUT_ADDED, output)

    def clear_outputs(self, wait: bool = False) -> None:
        if wait:
            self._clear_on_next_output = True
            return
        self.outputs.clear()
        self.emit(CellEvent.OUTPUTS_CLEARED)

    def set_output_mode(self, mode: OutputMode | str) -> None:
        mode = OutputMode(mode)
        if mode == self.output_mode:
            return
        if mode != OutputMode.HIDDEN:
            self._shown_mode = mode
        self.output_mode = mode
        self.emit(CellEvent.OUTPUT_MODE, mode)

    def show_outputs(self) -> None:
        """Show hidden outputs again, as they were shown before."""
        self.set_output_mode(self._shown_mode)

    def set_input_request(self, request: InputRequest | None) -> None:
        self.input_request = request
        self.emit(CellEvent.INPUT, request)


# --- stream text processing --------------------------------------------------

_BACKSPACE = re.compile(r"[^\n\b]\x08")


def _apply_backspaces(text: str) -> str:
    while "\b" in text:
        new = _BACKSPACE.sub("", text)
        if new == text:
            return text.replace("\b", "")
        text = new
    return text


def _collapse_line(line: str) -> str:
    """Collapse a completed line: text after a carriage return replaces the line."""
    if "\r" not in line:
        return line
    return next((part for part in reversed(line.split("\r")) if part), "")


def _collapse_tail(line: str) -> str:
    """Collapse the last (still incomplete) line.

    A trailing carriage return is kept, so that the next text replaces the line.
    """
    if "\r" not in line:
        return line
    if line.endswith("\r"):
        return _collapse_line(line[:-1]) + "\r"
    return line.rsplit("\r", 1)[1]


def append_stream_text(text: str, new: str) -> str:
    """Append *new* to the stream *text*, handling ``\\r`` and ``\\b`` like a terminal.

    Only the last line of *text* can change, so everything up to its last
    newline is stable. Views rely on that to render long outputs in chunks.
    """
    new = new.replace("\r\n", "\n")
    cut = text.rfind("\n") + 1
    stable, last = text[:cut], text[cut:]
    if "\r" not in last and "\r" not in new and "\b" not in new:
        return text + new
    tail = last + new
    if "\b" in new:
        tail = _apply_backspaces(tail)
    lines = tail.split("\n")
    collapsed = [_collapse_line(line) for line in lines[:-1]]
    collapsed.append(_collapse_tail(lines[-1]))
    return stable + "\n".join(collapsed)
