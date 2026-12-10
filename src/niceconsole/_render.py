"""Render Jupyter outputs (mime bundles) with NiceGUI elements."""

from __future__ import annotations

import functools
import html
import json
import re
from collections.abc import Callable
from typing import Any

from nicegui import ui

from ._ansi import ansi_to_html
from ._elements import RichHtml
from ._model import Output

_IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp")


@functools.cache
def _has_module(name: str) -> bool:
    import importlib.util

    return importlib.util.find_spec(name) is not None


def _mime_order() -> list[str]:
    order = [
        "application/vnd.plotly.v1+json",
        "application/javascript",
        "text/html",
        "text/markdown",
    ]
    order += ["image/svg+xml", *_IMAGE_TYPES]
    if _has_module("latex2mathml"):
        order.append("text/latex")
    order += ["application/json", "text/plain"]
    return order


def choose_mime(data: dict[str, Any]) -> str | None:
    """Pick the richest mime type of *data* that can be displayed."""
    for mime in _mime_order():
        if mime in data:
            return mime
    return None


def render_text(text: str, *, classes: str = "") -> ui.html:
    return ui.html(ansi_to_html(text), sanitize=False, tag="pre").classes(
        f"nc-text {classes}".strip()
    )


def render_mime_bundle(data: dict[str, Any], metadata: dict[str, Any]) -> None:
    """Render a mime bundle into the current container."""
    mime = choose_mime(data)
    if mime is None:
        if data:
            render_text(f"<unsupported output: {', '.join(data)}>", classes="nc-muted")
        return
    try:
        _RENDERERS[mime](
            data[mime],
            metadata.get(mime, {}) if isinstance(metadata.get(mime), dict) else {},
            mime,
        )
    except Exception as exc:  # fall back to plain text rather than showing nothing
        if mime != "text/plain" and "text/plain" in data:
            render_text(_as_text(data["text/plain"]))
        else:
            render_text(f"<failed to render {mime}: {exc}>", classes="nc-muted")


def render_output(output: Output) -> None:
    """Render a non-stream output into the current container."""
    if output.kind == "error":
        render_text(
            "\n".join(output.traceback) or f"{output.ename}: {output.evalue}",
            classes="nc-error",
        )
    elif output.metadata.get("pager"):
        with ui.element("div").classes("nc-pager"):
            render_mime_bundle(output.data, {})
    else:
        render_mime_bundle(output.data, output.metadata)


def _as_text(value: Any) -> str:
    if isinstance(value, list):  # nbformat allows multi-line strings as lists
        return "".join(value)
    return value if isinstance(value, str) else json.dumps(value)


def _render_plain(value: Any, meta: dict, mime: str) -> None:
    render_text(_as_text(value))


def _render_html(value: Any, meta: dict, mime: str) -> None:
    RichHtml(_as_text(value)).classes("nc-html")


def _render_javascript(value: Any, meta: dict, mime: str) -> None:
    RichHtml(javascript=_as_text(value)).classes("nc-html")


def _render_markdown(value: Any, meta: dict, mime: str) -> None:
    extras = ["fenced-code-blocks", "tables", "strike", "task_list"]
    if _has_module("latex2mathml"):
        extras.append("latex")
    ui.markdown(_as_text(value), extras=extras, sanitize=False).classes("nc-markdown")


def _render_image(value: Any, meta: dict, mime: str) -> None:
    if mime == "image/svg+xml":
        import base64

        src = (
            "data:image/svg+xml;base64,"
            + base64.b64encode(_as_text(value).encode()).decode()
        )
    else:
        src = f"data:{mime};base64,{_as_text(value).strip()}"
    image = ui.element("img").classes("nc-image")
    image.props["src"] = src
    for key in ("width", "height"):
        if isinstance(meta.get(key), (int, float)):
            image.props[key] = str(int(meta[key]))
    if meta.get("unconfined"):
        image.classes("nc-unconfined")


def _render_json(value: Any, meta: dict, mime: str) -> None:
    text = (
        value
        if isinstance(value, str)
        else json.dumps(value, indent=2, ensure_ascii=False, default=str)
    )
    ui.html(html.escape(text, quote=False), sanitize=False, tag="pre").classes(
        "nc-text nc-json"
    )


_LATEX_DELIMITERS = re.compile(
    r"^\s*(\$\$?|\\\[|\\\()(.*?)(\$\$?|\\\]|\\\))\s*$", re.DOTALL
)


def _render_latex(value: Any, meta: dict, mime: str) -> None:
    import latex2mathml.converter

    text = _as_text(value)
    match = _LATEX_DELIMITERS.match(text)
    source = match.group(2) if match else text
    display = "block" if not match or match.group(1) in ("$$", "\\[") else "inline"
    mathml = latex2mathml.converter.convert(source, display=display)
    ui.html(mathml, sanitize=False).classes("nc-latex")


def _render_plotly(value: Any, meta: dict, mime: str) -> None:
    figure = value if isinstance(value, dict) else json.loads(value)
    figure = {**figure, "config": {"responsive": True, **figure.get("config", {})}}
    ui.plotly(figure).classes("nc-plotly")


_RENDERERS: dict[str, Callable[[Any, dict, str], None]] = {
    "application/vnd.plotly.v1+json": _render_plotly,
    "application/javascript": _render_javascript,
    "text/html": _render_html,
    "text/markdown": _render_markdown,
    "image/svg+xml": _render_image,
    **{mime: _render_image for mime in _IMAGE_TYPES},
    "text/latex": _render_latex,
    "application/json": _render_json,
    "text/plain": _render_plain,
}
