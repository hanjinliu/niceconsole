from __future__ import annotations

from niceconsole._ansi import ansi_to_html, strip_ansi


def test_plain_text_is_escaped():
    assert ansi_to_html("<b>&</b>") == "&lt;b&gt;&amp;&lt;/b&gt;"


def test_basic_colors():
    html = ansi_to_html("\x1b[31mred\x1b[0m plain")
    assert html == '<span class="ansi-red-fg">red</span> plain'


def test_bold_and_bright_background():
    html = ansi_to_html("\x1b[1;102mX\x1b[22mY")
    assert html == '<span class="ansi-bright-green-bg ansi-bold">X</span><span class="ansi-bright-green-bg">Y</span>'


def test_256_and_true_colors():
    assert 'style="color:' in ansi_to_html("\x1b[38;5;196mX")
    assert 'style="background-color:rgb(1,2,3)"' in ansi_to_html("\x1b[48;2;1;2;3mX")
    assert 'class="ansi-yellow-fg"' in ansi_to_html("\x1b[38;5;3mX")


def test_inverse_swaps_colors():
    html = ansi_to_html("\x1b[7;31mX")
    assert "ansi-red-bg" in html
    assert "ansi-default-inverse-fg" in html


def test_other_sequences_are_dropped():
    assert ansi_to_html("a\x1b[2Kb\x1b]0;title\x07c") == "abc"


def test_linkify():
    html = ansi_to_html("see https://example.com/a?b=1.")
    assert html == 'see <a href="https://example.com/a?b=1" target="_blank" rel="noopener">https://example.com/a?b=1</a>.'
    assert "<a" not in ansi_to_html("https://example.com", linkify=False)


def test_strip_ansi():
    assert strip_ansi("\x1b[1;31mError\x1b[0m: x") == "Error: x"
