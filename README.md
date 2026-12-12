# niceconsole

[![PyPI - Version](https://img.shields.io/pypi/v/niceconsole.svg)](https://pypi.org/project/niceconsole)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/niceconsole.svg)](https://pypi.org/project/niceconsole)

A Jupyter QtConsole-like console built with [NiceGUI](https://nicegui.io).

- More handy than Jupyter Notebooks for quick interactive sessions.
- Richer output than QtConsole, including HTML, plotly figures, and LaTeX.

-----

## Installation

```console
pip install niceconsole -U
pip install niceconsole[latex] -U  # install with LaTeX support
```

## Usage

```console
niceconsole [native | browser | nogui] [options]
```

| Mode | Description |
| --- | --- |
| `native` | open the console in a native window |
| `browser` | open the console in your browser |
| `nogui` | only start the server and print the URL |

| Option | Description |
| --- | --- |
| `--port PORT` | port of the web server (default: a free port) |
| `--python PATH` | Python executable of the kernel (needs `ipykernel`) |

The server only listens on `127.0.0.1` and the URL contains a random token.

On Windows, the native window has no title bar: drag the header to move the window, double-click
it to maximize, and use the buttons at its right end to minimize, maximize and close. The
window is resized from its left, right and bottom edges.

## Settings

The settings button (the gear in the header) sets the defaults:

| Setting | Description |
| --- | --- |
| Open in | the window or the browser, when no mode is given (default: window) |
| Theme | system, light or dark |
| Font size | of the code and the text outputs |
| Compact layout | less space around the cells, to fit in a small window |

They are saved in `settings.json` in the user's configuration directory
(`%APPDATA%\niceconsole` on Windows, `~/Library/Application Support/niceconsole` on macOS,
`~/.config/niceconsole` on Linux). The buttons in the header switch the theme and the
layout of the current page only.

## Keyboard Shortcuts

Keyboard shortcuts are mostly based on Jupyter QtConsole.

| Key | Action |
| --- | --- |
| `Enter` | run the code if it is complete, otherwise insert a new line |
| `Shift+Enter` | run the code |
| `Ctrl+Enter` | insert a new line |
| `Tab` | indent or complete |
| `Shift+Tab` | show the documentation of the object at the cursor |
| `Up` / `Down` | browse the history (filtered by what you typed) |
| `Ctrl+C` | interrupt the kernel (when no text is selected) |
| `Ctrl+L` | clear the console |
| `Ctrl+.` | restart the kernel |

## License

`niceconsole` is distributed under the terms of the [BSD-3-Clause](https://spdx.org/licenses/BSD-3-Clause.html) license.
