"""Convert text with ANSI escape sequences into HTML."""

from __future__ import annotations

import html
import re

# CSI sequences (ESC [ ... final byte) and OSC sequences (ESC ] ... BEL/ST)
_ESCAPE = re.compile(
    r"\x1b\[([0-?]*)[ -/]*([@-~])|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]"
)
_URL = re.compile(r"\bhttps?://[^\s<>\"'`]+[^\s<>\"'`.,;:!?)\]]")

_NAMES = ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white")


def _xterm_256(n: int) -> str:
    if n < 16:
        return ""  # handled with classes
    if n < 232:
        n -= 16
        steps = (0, 95, 135, 175, 215, 255)
        return f"rgb({steps[n // 36]},{steps[(n // 6) % 6]},{steps[n % 6]})"
    level = 8 + (n - 232) * 10
    return f"rgb({level},{level},{level})"


class _Style:
    __slots__ = ("bold", "faint", "italic", "underline", "inverse", "fg", "bg")

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.bold = self.faint = self.italic = self.underline = self.inverse = False
        self.fg: str | None = None  # "c:<class>" or "s:<css color>"
        self.bg: str | None = None

    def is_default(self) -> bool:
        return not (
            self.bold
            or self.faint
            or self.italic
            or self.underline
            or self.inverse
            or self.fg
            or self.bg
        )

    def apply(self, params: str) -> None:
        codes = (
            [int(p) if p.isdigit() else 0 for p in params.split(";")] if params else [0]
        )
        i = 0
        while i < len(codes):
            code = codes[i]
            if code == 0:
                self.reset()
            elif code == 1:
                self.bold = True
            elif code == 2:
                self.faint = True
            elif code == 3:
                self.italic = True
            elif code == 4:
                self.underline = True
            elif code == 7:
                self.inverse = True
            elif code == 22:
                self.bold = self.faint = False
            elif code == 23:
                self.italic = False
            elif code == 24:
                self.underline = False
            elif code == 27:
                self.inverse = False
            elif 30 <= code <= 37:
                self.fg = f"c:ansi-{_NAMES[code - 30]}-fg"
            elif 90 <= code <= 97:
                self.fg = f"c:ansi-bright-{_NAMES[code - 90]}-fg"
            elif 40 <= code <= 47:
                self.bg = f"c:ansi-{_NAMES[code - 40]}-bg"
            elif 100 <= code <= 107:
                self.bg = f"c:ansi-bright-{_NAMES[code - 100]}-bg"
            elif code == 39:
                self.fg = None
            elif code == 49:
                self.bg = None
            elif code in (38, 48) and i + 1 < len(codes):
                color = None
                if codes[i + 1] == 5 and i + 2 < len(codes):
                    n = codes[i + 2]
                    if n < 8:
                        color = f"c:ansi-{_NAMES[n]}-{'fg' if code == 38 else 'bg'}"
                    elif n < 16:
                        color = f"c:ansi-bright-{_NAMES[n - 8]}-{'fg' if code == 38 else 'bg'}"
                    else:
                        color = f"s:{_xterm_256(n)}"
                    i += 2
                elif codes[i + 1] == 2 and i + 4 < len(codes):
                    r, g, b = codes[i + 2 : i + 5]
                    color = f"s:rgb({r},{g},{b})"
                    i += 4
                if code == 38:
                    self.fg = color
                else:
                    self.bg = color
            i += 1

    def open_tag(self) -> str:
        classes: list[str] = []
        styles: list[str] = []
        fg, bg = (self.bg, self.fg) if self.inverse else (self.fg, self.bg)
        if self.inverse:
            # swapped default colors
            fg = fg or "c:ansi-default-inverse-fg"
            bg = bg or "c:ansi-default-inverse-bg"
        for value, prop in ((fg, "color"), (bg, "background-color")):
            if value is None:
                continue
            if value.startswith("c:"):
                cls = value[2:]
                if prop == "color" and cls.endswith("-bg"):
                    cls = cls[:-3] + "-fg"
                elif prop == "background-color" and cls.endswith("-fg"):
                    cls = cls[:-3] + "-bg"
                classes.append(cls)
            else:
                styles.append(f"{prop}:{value[2:]}")
        if self.bold:
            classes.append("ansi-bold")
        if self.faint:
            classes.append("ansi-faint")
        if self.italic:
            classes.append("ansi-italic")
        if self.underline:
            classes.append("ansi-underline")
        attrs = ""
        if classes:
            attrs += f' class="{" ".join(classes)}"'
        if styles:
            attrs += f' style="{";".join(styles)}"'
        return f"<span{attrs}>"


def _linkify(escaped: str) -> str:
    return _URL.sub(
        lambda m: (
            f'<a href="{m.group(0)}" target="_blank" rel="noopener">{m.group(0)}</a>'
        ),
        escaped,
    )


def ansi_to_html(text: str, *, linkify: bool = True) -> str:
    """Convert *text* containing ANSI SGR sequences into escaped HTML."""
    if "\x1b" not in text:
        escaped = html.escape(text, quote=False)
        return _linkify(escaped) if linkify and "http" in text else escaped

    style = _Style()
    parts: list[str] = []
    in_span = False
    pos = 0
    for match in _ESCAPE.finditer(text):
        chunk = text[pos : match.start()]
        if chunk:
            escaped = html.escape(chunk, quote=False)
            parts.append(_linkify(escaped) if linkify and "http" in chunk else escaped)
        pos = match.end()
        if match.group(2) != "m":
            continue  # cursor movement, OSC, ...: ignore
        if in_span:
            parts.append("</span>")
            in_span = False
        style.apply(match.group(1) or "")
        if not style.is_default():
            parts.append(style.open_tag())
            in_span = True
    chunk = text[pos:]
    if chunk:
        escaped = html.escape(chunk, quote=False)
        parts.append(_linkify(escaped) if linkify and "http" in chunk else escaped)
    if in_span:
        parts.append("</span>")
    return "".join(parts)


def strip_ansi(text: str) -> str:
    return _ESCAPE.sub("", text)
