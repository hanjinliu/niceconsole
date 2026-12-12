"""NiceGUI views of the console model."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from nicegui import ui
from nicegui.element import Element
from nicegui.events import GenericEventArguments

from ._ansi import ansi_to_html
from ._elements import ConsoleInput, OutputScroll, ScrollFollow
from ._model import Cell, CellEvent, CellState, InputRequest, Output, OutputMode
from ._render import render_output, render_text
from ._session import ConsoleSession, KernelStatus, SessionEvent
from ._settings import FONT_SIZES, Settings, load_settings, save_settings, settings_path

# stream output is re-rendered at most this often (seconds)
STREAM_UPDATE_INTERVAL = 0.05
# completed lines are moved into a static chunk once the live part is this long
STREAM_CHUNK_SIZE = 20_000


def _tool_button(icon: str, title: str, attributes: str, classes: str = "") -> str:
    return (
        f'<button type="button" class="nc-tool-btn {classes}" title="{title}" '
        f'{attributes}><i class="material-icons">{icon}</i></button>'
    )


# toolbars shown on hover over the code and over the outputs of a cell; the CSS
# shows the output mode buttons that make sense in the current mode
_INPUT_TOOLS = _tool_button("content_copy", "Copy code", 'data-copy="code"')
_OUTPUT_TOOLS = _tool_button("content_copy", "Copy output", 'data-copy="output"')
_OUTPUT_TOOLS += "".join(
    _tool_button(icon, title, f'data-mode="{mode}"', f"nc-btn-{mode}")
    for mode, icon, title in (
        ("compact", "unfold_less", "Compact view"),
        ("normal", "unfold_more", "Expand"),
        ("hidden", "visibility_off", "Hide output"),
    )
)
# copying is done in the browser (see js/copy.js), mode changes on the server
_ON_TOOL_CLICK = """(e) => {
    const button = e.target.closest("button");
    if (button?.dataset.copy) ncCopy(button, button.dataset.copy);
    else if (button?.dataset.mode) emit(button.dataset.mode);
}"""
# clicking the buttons should not take the focus from the editor
_KEEP_FOCUS = "(e) => e.preventDefault()"
# the segmented buttons of the settings dialog
_TOGGLE_PROPS = "no-caps unelevated dense toggle-color=primary"
# the buttons of the native window without a title bar, shown by js/window.js
_WINDOW_BUTTONS = "".join(
    f'<button type="button" class="nc-window-btn {classes}" title="{title}" '
    f'data-window="{action}">{icons}</button>'
    for action, title, icons, classes in (
        ("minimize", "Minimize", '<i class="material-icons">remove</i>', ""),
        (
            "toggle_maximize",
            "Maximize or restore",
            '<i class="material-icons nc-icon-maximize">crop_square</i>'
            '<i class="material-icons nc-icon-restore">filter_none</i>',
            "",
        ),
        ("close", "Close", '<i class="material-icons">close</i>', "nc-window-close"),
    )
)

_STATUS_TEXT = {
    KernelStatus.STARTING: "starting",
    KernelStatus.IDLE: "idle",
    KernelStatus.BUSY: "busy",
    KernelStatus.RESTARTING: "restarting",
    KernelStatus.DEAD: "dead",
}


class StreamView:
    """A growing stdout/stderr output.

    Completed lines never change (see ``append_stream_text``), so they are
    moved into static chunks and only the tail is re-sent on every update.
    """

    def __init__(self, output: Output) -> None:
        self.output = output
        self._frozen = 0
        self.container = ui.element("div").classes(f"nc-stream nc-{output.name}")
        with self.container:
            self._chunks = ui.element("div")
            self._live = ui.html("", sanitize=False, tag="pre").classes("nc-text")
        self.update()

    def update(self) -> None:
        text = self.output.visible_text
        stable_end = text.rfind("\n") + 1
        if stable_end - self._frozen > STREAM_CHUNK_SIZE:
            with self._chunks:
                render_text(text[self._frozen : stable_end])
            self._frozen = stable_end
        self._live.set_content(ansi_to_html(text[self._frozen :]))


class OutputView:
    """One output row: a prompt column and the rendered output."""

    def __init__(self, output: Output) -> None:
        self.output = output
        self.stream: StreamView | None = None
        self.row = ui.element("div").classes("nc-row nc-output-row")
        if output.kind in ("stream", "error"):
            self.row.classes("nc-follow")  # text: keep its end in view while it grows
        with self.row:
            prompt = ""
            if output.kind == "execute_result" and output.execution_count is not None:
                prompt = f"Out[{output.execution_count}]:"
            ui.label(prompt).classes("nc-prompt nc-prompt-out")
            self.body = ui.element("div").classes("nc-output-body")
        self.render()

    def render(self) -> None:
        self.body.clear()
        with self.body:
            if self.output.kind == "stream":
                self.stream = StreamView(self.output)
            else:
                render_output(self.output)

    def update(self) -> None:
        if self.stream is not None:
            self.stream.update()
        else:
            self.render()


class CellView:
    """A cell: the executed code followed by its outputs."""

    def __init__(self, cell: Cell, session: ConsoleSession) -> None:
        self.cell = cell
        self.session = session
        self._outputs: dict[Output, OutputView] = {}
        self._dirty: dict[Output, None] = {}
        self._flush_handle: asyncio.TimerHandle | None = None
        self._input_row: Element | None = None

        if cell.kind == "info":
            self.root = ui.label(cell.code).classes("nc-info")
            return

        self.root = ui.element("div").classes("nc-cell")
        with self.root:
            with ui.element("div").classes("nc-row nc-input-row"):
                self.prompt = ui.label("").classes("nc-prompt nc-prompt-in")
                ui.html(cell.code_html, sanitize=False, tag="pre").classes("nc-code")
                self._tools(_INPUT_TOOLS, "nc-input-tools")
            self.output_area = ui.element("div")
            with self.output_area:
                self.outputs_box = OutputScroll().classes("nc-outputs")
                with self.outputs_box:
                    for output in cell.outputs:
                        self._outputs[output] = OutputView(output)
                with ui.element("div").classes("nc-row nc-outputs-hidden") as hidden:
                    ui.label("").classes("nc-prompt")
                    self._hidden_label = ui.label("").classes("nc-hidden-label")
                hidden.on("click", cell.show_outputs)
                hidden.on("mousedown", js_handler=_KEEP_FOCUS)
                self._tools(_OUTPUT_TOOLS, "nc-output-tools", self._on_output_tool)
            # input() prompts stay visible even when the outputs are hidden
            self.stdin_box = ui.element("div").classes("nc-stdin-box")
        self._update_state()
        self._update_output_area()
        if cell.input_request is not None:
            self._show_input(cell.input_request)
        cell.subscribe(self._on_event)

    def dispose(self) -> None:
        self.cell.unsubscribe(self._on_event)
        if self._flush_handle is not None:
            self._flush_handle.cancel()

    def _on_event(self, event: CellEvent, payload: Any) -> None:
        if self.root.is_deleted:
            self.dispose()
            return
        if event == CellEvent.OUTPUT_ADDED:
            self._flush()
            with self.outputs_box:
                self._outputs[payload] = OutputView(payload)
            self._update_output_area()
        elif event == CellEvent.OUTPUT_CHANGED:
            self._dirty[payload] = None
            if self._flush_handle is None:
                loop = asyncio.get_running_loop()
                self._flush_handle = loop.call_later(
                    STREAM_UPDATE_INTERVAL, self._flush
                )
        elif event == CellEvent.OUTPUTS_CLEARED:
            self._dirty.clear()
            self._outputs.clear()
            self.outputs_box.clear()
            self._update_output_area()
        elif event == CellEvent.OUTPUT_MODE:
            self._update_output_area()
        elif event == CellEvent.STATE:
            self._flush()
            self._update_state()
        elif event == CellEvent.INPUT:
            self._show_input(payload)

    def _flush(self) -> None:
        self._flush_handle = None
        dirty, self._dirty = self._dirty, {}
        for output in dirty:
            view = self._outputs.get(output)
            if view is not None:
                view.update()

    def _update_state(self) -> None:
        cell = self.cell
        count = "*" if not cell.state.finished else (cell.execution_count or " ")
        self.prompt.set_text(f"In [{count}]:")
        self.root.classes(remove="nc-queued nc-running nc-failed nc-aborted")
        if cell.state in (CellState.QUEUED, CellState.RUNNING, CellState.ABORTED):
            self.root.classes(f"nc-{cell.state.value}")
        elif cell.state == CellState.ERROR:
            self.root.classes("nc-failed")

    @staticmethod
    def _tools(
        html: str,
        classes: str,
        on_mode: Callable[[GenericEventArguments], Any] | None = None,
    ) -> None:
        """Add a toolbar which is shown on hover."""
        tools = ui.html(html, sanitize=False).classes(f"nc-tools {classes}")
        tools.on("click", on_mode, js_handler=_ON_TOOL_CLICK)
        tools.on("mousedown", js_handler=_KEEP_FOCUS)

    def _update_output_area(self) -> None:
        mode = self.cell.output_mode
        count = len(self.cell.outputs)
        classes = f"nc-output-area nc-mode-{mode.value}"
        if count:
            classes += " nc-has-outputs"
        self.output_area.classes(replace=classes)
        if mode == OutputMode.HIDDEN:
            plural = "" if count == 1 else "s"
            self._hidden_label.set_text(f"{count} output{plural} hidden")

    def _on_output_tool(self, e: GenericEventArguments) -> None:
        mode = e.args[0] if isinstance(e.args, list) and e.args else e.args
        if mode in {m.value for m in OutputMode}:
            self.cell.set_output_mode(mode)

    def _show_input(self, request: InputRequest | None) -> None:
        if self._input_row is not None:
            self._input_row.delete()
            self._input_row = None
        if request is None:
            return
        with self.stdin_box:
            self._input_row = ui.element("div").classes(
                "nc-row nc-output-row nc-input-request"
            )
            with self._input_row:
                ui.label("").classes("nc-prompt")
                with ui.element("div").classes("nc-output-body nc-stdin"):
                    ui.label(request.prompt).classes("nc-stdin-prompt")
                    field = ui.input(password=request.password).props(
                        "dense borderless autofocus"
                    )
                    field.classes("nc-stdin-field")

                    def submit() -> None:
                        self.session.send_input(self.cell, field.value or "")

                    field.on("keydown.enter", submit)


class ConsoleView:
    """The whole page: header, cells and the input editor."""

    def __init__(
        self,
        session: ConsoleSession,
        *,
        settings: Settings,
        on_exit: Callable[[], Any],
    ) -> None:
        self.session = session
        self._on_exit = on_exit
        self._cell_views: list[CellView] = []
        self.dark = ui.dark_mode(settings.dark)
        # the compact layout and the font size change variables of the stylesheet
        dense = "nc-dense" if settings.compact else None
        self._body = ui.query("body").classes(add=dense)
        self._set_font_size(settings.font_size)

        with ui.header(elevated=False).classes("nc-header"):
            ui.label("niceconsole").classes("nc-title")
            with ui.element("div").classes("nc-status"):
                self.status_dot = ui.element("span").classes("nc-status-dot")
                self.status_label = ui.label("")
            ui.space()
            self._button("stop", "Interrupt (Ctrl+C)", self._interrupt)
            self._button(
                "restart_alt", "Restart kernel (Ctrl+.)", self._confirm_restart
            )
            self._button("delete_sweep", "Clear console (Ctrl+L)", self._clear)
            self._button("density_small", "Toggle compact layout", self._toggle_compact)
            self._button("contrast", "Toggle dark mode", self._toggle_dark)
            self._button("settings", "Settings", self._open_settings)
            buttons = ui.html(_WINDOW_BUTTONS, sanitize=False)
            buttons.classes("nc-window-buttons")
            buttons.on("click", js_handler="(e) => ncWindowButton(e)")
            buttons.on("mousedown", js_handler=_KEEP_FOCUS)

        with ScrollFollow().classes("nc-console") as self.scroller:
            self.banner = ui.html("", sanitize=False, tag="pre").classes("nc-banner")
            self.cells_box = ui.element("div").classes("nc-cells")
            with self.cells_box:
                for cell in session.cells:
                    self._add_cell(cell)
            with ui.element("div").classes("nc-cell nc-prompt-cell"):
                with ui.element("div").classes("nc-row"):
                    ui.label("In [ ]:").classes("nc-prompt nc-prompt-in")
                    self.editor = ConsoleInput(
                        session.history,
                        placeholder="Enter: run  ·  Ctrl+Enter: new line  ·  Tab: complete  ·  Shift+Tab: help",
                    ).classes("nc-input")
        self.editor.on("execute", self._execute)
        self.editor.on("request", self._handle_request)
        self.editor.on("interrupt", self._interrupt)
        self.editor.on("clear", self._clear)
        self.editor.on("restart", self._confirm_restart)

        self._restart_dialog = self._build_restart_dialog()
        # filled when it is opened, with the settings saved at that time
        self._settings_dialog = ui.dialog().props("no-refocus")
        self._settings_dialog.on("hide", self.editor.focus)
        self._set_banner(session.banner)
        self._set_status(session.status)
        session.subscribe(self._on_event)
        ui.context.client.on_delete(self._dispose)

    @staticmethod
    def _button(icon: str, tooltip: str, handler: Callable[[], Any]) -> None:
        ui.button(icon=icon, on_click=handler).props(
            "flat round dense size=sm"
        ).classes("nc-tool").tooltip(tooltip)

    def _build_restart_dialog(self) -> ui.dialog:
        # no-refocus: the editor gets the focus back, whichever button opened the dialog
        with ui.dialog().props("no-refocus") as dialog, ui.card().classes("nc-dialog"):
            ui.label("Restart the kernel? All variables will be lost.")
            with ui.row().classes("nc-dialog-buttons"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Restart", on_click=lambda: dialog.submit(True)).props(
                    "unelevated autofocus"
                )
        return dialog

    def _open_settings(self) -> None:
        settings = load_settings()

        def on_change(name: str) -> Callable[[Any], None]:
            return lambda e: self._change_setting(settings, name, e.value)

        sizes = sorted({*FONT_SIZES, settings.font_size})
        dialog = self._settings_dialog
        dialog.clear()
        with dialog, ui.card().classes("nc-dialog nc-settings"):
            ui.label("Settings").classes("nc-dialog-title")
            with ui.element("div").classes("nc-settings-grid"):
                ui.label("Open in")
                ui.toggle(
                    {"native": "Window", "browser": "Browser"},
                    value=settings.mode,
                    on_change=on_change("mode"),
                ).props(_TOGGLE_PROPS)
                ui.label("Theme")
                ui.toggle(
                    {"auto": "System", "light": "Light", "dark": "Dark"},
                    value=settings.theme,
                    on_change=on_change("theme"),
                ).props(_TOGGLE_PROPS)
                ui.label("Font size")
                ui.select(
                    {size: f"{size:g} px" for size in sizes},
                    value=settings.font_size,
                    on_change=on_change("font_size"),
                ).props("dense outlined options-dense").classes("nc-settings-select")
                ui.label("Compact layout")
                ui.switch(value=settings.compact, on_change=on_change("compact"))
            ui.label(
                "The theme, the font size and the layout change now, 'Open in' the"
                " next time niceconsole starts (unless a mode is given, as in"
                " 'niceconsole browser'). Saved in:"
            ).classes("nc-settings-note")
            ui.label(str(settings_path())).classes("nc-settings-path")
            with ui.row().classes("nc-dialog-buttons"):
                ui.button("Close", on_click=dialog.close).props("flat autofocus")
        dialog.open()

    def _change_setting(self, settings: Settings, name: str, value: Any) -> None:
        if value is None:
            return
        setattr(settings, name, value)
        try:
            save_settings(settings)
        except OSError as e:
            ui.notify(f"The settings could not be saved: {e}", type="negative")
        # this page follows the new defaults right away
        if name == "theme":
            self.dark.value = settings.dark
        elif name == "compact" and value:
            self._body.classes(add="nc-dense")
        elif name == "compact":
            self._body.classes(remove="nc-dense")
        elif name == "font_size":
            self._set_font_size(value)

    def _set_font_size(self, size: float) -> None:
        self._body.style(f"--nc-font-size: {size:g}px")

    def _dispose(self) -> None:
        self.session.unsubscribe(self._on_event)
        for view in self._cell_views:
            view.dispose()
        self._cell_views.clear()

    def _add_cell(self, cell: Cell) -> None:
        self._cell_views.append(CellView(cell, self.session))

    # --- session events ---
    def _on_event(self, event: SessionEvent, payload: Any) -> None:
        if event == SessionEvent.CELL_ADDED:
            with self.cells_box:
                self._add_cell(payload)
        elif event == SessionEvent.CELLS_CLEARED:
            for view in self._cell_views:
                view.dispose()
            self._cell_views.clear()
            self.cells_box.clear()
            with self.cells_box:
                for cell in self.session.cells:
                    self._add_cell(cell)
        elif event == SessionEvent.STATUS:
            self._set_status(payload)
        elif event == SessionEvent.BANNER:
            self._set_banner(payload)
        elif event == SessionEvent.HISTORY:
            self.editor.run_method("setHistory", payload)
        elif event == SessionEvent.HISTORY_ADDED:
            self.editor.run_method("addHistory", payload)
        elif event == SessionEvent.SET_NEXT_INPUT:
            self.editor.set_value(payload)
        elif event == SessionEvent.EXIT:
            self._on_exit()

    def _set_status(self, status: KernelStatus) -> None:
        self.status_label.set_text(_STATUS_TEXT[status])
        self.status_dot.classes(replace=f"nc-status-dot nc-status-{status.value}")

    def _set_banner(self, banner: str) -> None:
        self.banner.set_content(ansi_to_html(banner.strip()))
        self.banner.set_visibility(bool(banner.strip()))

    # --- actions ---
    def _execute(self, e: GenericEventArguments) -> None:
        self.session.execute(e.args["code"])
        self.scroller.scroll_to_bottom()

    async def _handle_request(self, e: GenericEventArguments) -> None:
        args = e.args
        result: Any = None
        try:
            kind = args["kind"]
            if kind == "is_complete":
                status, indent = await self.session.is_complete(args["code"])
                result = {"status": status, "indent": indent}
            elif kind == "complete":
                result = await self.session.complete(args["code"], int(args["cursor"]))
            elif kind == "inspect":
                data = await self.session.inspect(args["code"], int(args["cursor"]))
                if data and "text/plain" in data:
                    text = data["text/plain"]
                    if args.get("call_tip"):
                        text = _shorten_call_tip(text)
                    result = {"html": ansi_to_html(text)}
        finally:
            self.editor.resolve(args["id"], result)

    async def _interrupt(self) -> None:
        await self.session.interrupt()

    async def _confirm_restart(self) -> None:
        confirmed = await self._restart_dialog
        self.editor.focus()
        if confirmed:
            await self.session.restart()

    def _clear(self) -> None:
        self.session.clear()
        self.editor.focus()

    def _toggle_compact(self) -> None:
        self._body.classes(toggle="nc-dense")

    async def _toggle_dark(self) -> None:
        if self.dark.value is None:  # auto mode: ask the browser what is shown now
            is_dark = await ui.run_javascript(
                'document.body.classList.contains("body--dark")'
            )
            self.dark.value = not is_dark
        else:
            self.dark.value = not self.dark.value


def _shorten_call_tip(text: str, max_lines: int = 12) -> str:
    """Keep the signature and the beginning of the docstring."""
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text
    return "\n".join([*lines[:max_lines], "..."])
