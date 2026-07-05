"""Shared look-and-feel for the phish-pond CLI.

This is a deliberate ~50-line copy, not a shared library import: the ten suite
tools are separate installables that merely agree on a palette so they *feel*
like one product. Keeping the copy local means phish-pond has no cross-tool
dependency to break.
"""
from __future__ import annotations

import os
import sys

from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.theme import Theme

# Suite palette — identical names/values across all ten tools on purpose.
SUITE_THEME = Theme(
    {
        "primary": "bold cyan",
        "accent": "magenta",
        "ok": "bold green",
        "warn": "yellow",
        "danger": "bold red",
        "muted": "grey62",
        "heading": "bold white on default",
    }
)


def _color_disabled() -> bool:
    # Honor the de-facto NO_COLOR standard plus an explicit opt-out env var.
    return bool(os.environ.get("NO_COLOR")) or os.environ.get("PHISH_POND_PLAIN") == "1"


def make_console(*, plain: bool = False, stderr: bool = False) -> Console:
    """Build a Console that degrades to unstyled text off-TTY or when asked.

    We route human output to stderr by default so stdout stays clean for
    ``--json`` piping; callers that want the banner/tables on stdout pass
    ``stderr=False``.
    """
    force_plain = plain or _color_disabled()
    return Console(
        theme=SUITE_THEME,
        stderr=stderr,
        no_color=force_plain,
        # force_terminal stays None so a redirected pipe correctly reports
        # is_terminal == False and we drop styling automatically.
        highlight=False,
    )


def supports_unicode(console: Console) -> bool:
    """Whether the console's target encoding can carry emoji/box glyphs.

    A Windows legacy console reports cp1252 here; emitting an emoji or a ✓ down
    rich's win32 renderer raises UnicodeEncodeError and takes the whole command
    down. We check once and fall back to ASCII rather than crash on someone's
    non-UTF-8 terminal.
    """
    enc = getattr(console.file, "encoding", None) or "utf-8"
    try:
        "🎣✓✗–".encode(enc)
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def banner(console: Console, tagline: str = "authorized awareness training, humanely bounded") -> None:
    """One compact branded header per invocation. Silent in plain/non-TTY mode."""
    if not console.is_terminal:
        return
    label = "🎣 phish-pond" if supports_unicode(console) else "phish-pond"
    title = Text(label, style="primary")
    console.print(
        Panel(
            Text(tagline, style="muted"),
            title=title,
            title_align="left",
            border_style="accent",
            padding=(0, 2),
            expand=False,
        )
    )


def is_plain(console: Console) -> bool:
    return (not console.is_terminal) or console.no_color
