from __future__ import annotations

import pytest

from niceconsole._model import (
    MAX_STREAM_CHARS,
    TRUNCATION_NOTICE,
    Cell,
    CellEvent,
    CellState,
    Output,
    OutputMode,
    append_stream_text,
)


@pytest.mark.parametrize(
    ("chunks", "expected"),
    [
        (["abc", "def"], "abcdef"),
        (["a\r\nb"], "a\nb"),
        (["abc\r", "\ndef"], "abc\ndef"),  # \r\n split between messages
        (["10%\r", "20%\r", "30%"], "30%"),
        (["10%\r20%\r"], "20%\r"),  # the next text replaces the line
        (["line\n", "50%\r", "100%\n", "done"], "line\n100%\ndone"),
        (["first\nsecond\rTHIRD"], "first\nTHIRD"),
        (["abc\b\bX"], "aX"),
    ],
)
def test_append_stream_text(chunks: list[str], expected: str):
    text = ""
    for chunk in chunks:
        text = append_stream_text(text, chunk)
    assert text == expected


def test_stable_prefix_is_kept():
    text = append_stream_text("done\nprogress 1\r", "progress 2\r")
    assert text.startswith("done\n")
    assert Output("stream", text=text).visible_text == "done\nprogress 2"


def test_cell_merges_streams():
    cell = Cell("print()")
    events: list[CellEvent] = []
    cell.subscribe(lambda event, payload: events.append(event))
    cell.append_stream("stdout", "a")
    cell.append_stream("stdout", "b")
    cell.append_stream("stderr", "c")
    assert [(o.name, o.text) for o in cell.outputs] == [("stdout", "ab"), ("stderr", "c")]
    assert events == [CellEvent.OUTPUT_ADDED, CellEvent.OUTPUT_CHANGED, CellEvent.OUTPUT_ADDED]


def test_clear_output_wait():
    cell = Cell("")
    cell.append_stream("stdout", "old")
    cell.clear_outputs(wait=True)
    assert len(cell.outputs) == 1
    cell.add_output(Output("display_data", data={"text/plain": "new"}))
    assert [o.kind for o in cell.outputs] == ["display_data"]


def test_stream_truncation():
    output = Output("stream", name="stdout")
    line = "x" * 99 + "\n"
    output.append_text(line * (MAX_STREAM_CHARS // len(line) + 10))
    assert output.truncated
    assert output.text.endswith(TRUNCATION_NOTICE)
    assert len(output.text) <= MAX_STREAM_CHARS + len(TRUNCATION_NOTICE)
    before = output.text
    output.append_text("more")
    assert output.text == before


def test_cell_state():
    cell = Cell("1")
    assert cell.state == CellState.QUEUED and not cell.state.finished
    cell.set_state(CellState.OK, 3)
    assert cell.state.finished and cell.execution_count == 3
    assert Cell("message", kind="info").state.finished
    assert "<span" in Cell("x = 1").code_html


def test_output_mode():
    cell = Cell("1")
    modes: list[OutputMode] = []
    cell.subscribe(lambda event, payload: modes.append(payload) if event == CellEvent.OUTPUT_MODE else None)
    assert cell.output_mode == OutputMode.NORMAL
    cell.set_output_mode("compact")
    cell.set_output_mode(OutputMode.COMPACT)  # unchanged: no event
    cell.set_output_mode(OutputMode.HIDDEN)
    cell.show_outputs()  # back to the compact view
    assert cell.output_mode == OutputMode.COMPACT
    assert modes == [OutputMode.COMPACT, OutputMode.HIDDEN, OutputMode.COMPACT]
    with pytest.raises(ValueError):
        cell.set_output_mode("tiny")
