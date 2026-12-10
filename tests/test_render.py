from __future__ import annotations

import importlib.util

import pytest

from niceconsole._render import choose_mime


@pytest.mark.parametrize(
    ("mimes", "expected"),
    [
        (["text/plain", "text/html"], "text/html"),
        (["text/plain", "image/png"], "image/png"),
        (["text/plain", "image/svg+xml", "image/png"], "image/svg+xml"),
        (["text/plain", "text/markdown"], "text/markdown"),
        (["text/plain", "application/vnd.plotly.v1+json", "text/html"], "application/vnd.plotly.v1+json"),
        (["text/plain", "application/json"], "application/json"),
        (["text/plain"], "text/plain"),
        (["application/x-unknown"], None),
        ([], None),
    ],
)
def test_choose_mime(mimes: list[str], expected: str | None):
    assert choose_mime(dict.fromkeys(mimes, "")) == expected


def test_latex_needs_latex2mathml():
    expected = "text/latex" if importlib.util.find_spec("latex2mathml") else "text/plain"
    assert choose_mime({"text/plain": "", "text/latex": ""}) == expected
