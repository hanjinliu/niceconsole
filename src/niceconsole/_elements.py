"""Custom NiceGUI elements backed by the JavaScript components in ``js/``."""

from __future__ import annotations

# importing the CodeMirror element registers the "nicegui-codemirror" ES module,
# which the console input imports
import nicegui.elements.codemirror  # noqa: F401
from nicegui.element import Element


class ConsoleInput(Element, component="js/console_input.js"):
    """The code editor at the bottom of the console.

    Events (``e.args``):
        - ``execute``: ``{"code"}``
        - ``request``: ``{"id", "kind", ...}``, answer with ``resolve(id, result)``
        - ``interrupt``, ``clear``, ``restart``: no arguments
    """

    def __init__(self, history: list[str], *, placeholder: str = "") -> None:
        super().__init__()
        self._props["history"] = list(history)
        self._props["placeholder"] = placeholder

    def resolve(self, request_id: int, result: object) -> None:
        self.run_method("resolveRequest", request_id, result)

    def set_value(self, text: str) -> None:
        self.run_method("setValue", text)

    def focus(self) -> None:
        self.run_method("focus")


class RichHtml(Element, component="js/rich_html.js"):
    """HTML output whose ``<script>`` tags are executed (like in Jupyter)."""

    def __init__(self, content: str = "", *, javascript: str = "") -> None:
        super().__init__()
        self._props["content"] = content
        self._props["javascript"] = javascript

    def set_content(self, content: str) -> None:
        self._props["content"] = content
        self.update()


class OutputScroll(Element, component="js/output_scroll.js"):
    """The scrolled outputs of a cell; growing text output keeps its end in view."""


class ScrollFollow(Element, component="js/scroll_follow.js"):
    """A container which keeps the page scrolled to the bottom while it grows."""

    def scroll_to_bottom(self) -> None:
        self.run_method("scrollToBottom")
