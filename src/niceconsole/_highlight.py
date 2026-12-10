"""Syntax highlighting of executed code with pygments (imported lazily)."""

from __future__ import annotations

import functools
import html
from typing import Any


@functools.cache
def _lexer_and_formatter() -> tuple[Any, Any]:
    from pygments.formatters import HtmlFormatter

    try:
        from ipython_pygments_lexers import IPython3Lexer

        lexer = IPython3Lexer()
    except ImportError:
        from pygments.lexers import PythonLexer

        lexer = PythonLexer()
    return lexer, HtmlFormatter(nowrap=True)


def highlight_python(code: str) -> str:
    """Return the highlighted HTML (without a wrapping element) of *code*."""
    try:
        from pygments import highlight

        lexer, formatter = _lexer_and_formatter()
        result = highlight(code, lexer, formatter)
    except Exception:
        return html.escape(code, quote=False)
    # pygments always appends a newline
    return result[:-1] if result.endswith("\n") and not code.endswith("\n") else result


def warm_up() -> None:
    """Import the heavy modules in advance."""
    highlight_python("import os")
