"""A rich IPython console built with NiceGUI."""

__version__ = "0.0.1"

__all__ = ["main"]


def main(argv: list[str] | None = None) -> None:
    """Start niceconsole (the same as the ``niceconsole`` command)."""
    from niceconsole._cli import main as _main

    _main(argv)
