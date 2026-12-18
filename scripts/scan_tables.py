"""Shared terminal layout. Use Rich when installed, including the copy shipped with pip."""

from __future__ import annotations

import os
import re
import shutil
import sys
import textwrap
from contextlib import contextmanager

try:
    from rich import box
    from rich.console import Console
    from rich.table import Table
    from rich.text import Text
except ImportError:
    try:
        from pip._vendor.rich import box
        from pip._vendor.rich.console import Console
        from pip._vendor.rich.table import Table
        from pip._vendor.rich.text import Text
    except ImportError:
        Console = None

GOOD = "bold green"
WARN = "bold yellow"
BAD = "bold red"
ACCENT = "bold cyan"
MUTED = "dim"
CONTROL = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x1f\x7f-\x9f]")


def clean(value):
    return CONTROL.sub("", str(value).expandtabs(2))


def cell(value, style=""):
    return clean(value), style


def badge(status):
    label, style = {
        "PASS": ("✓ PASS", GOOD),
        "REPORT": ("! REVIEW", WARN),
        "REGRESSION": ("↑ REGRESSION", "bold dark_orange"),
        "IMPROVED": ("↓ IMPROVED", ACCENT),
        "SKIPPED": ("– SKIPPED", MUTED),
        "INFO": ("· INFO", ACCENT),
        "FAIL": ("× FAIL", BAD),
    }[status]
    return cell(label, style)


class Report:
    def __init__(self):
        self.width = min(shutil.get_terminal_size((96, 24)).columns, 116)
        self.narrow = self.width < 74
        self.console = None
        self.ascii = not "─".encode(sys.stdout.encoding or "utf-8", "ignore")
        if Console and not self.ascii:
            self.console = Console(
                width=self.width, highlight=False, markup=False, emoji=False, no_color="NO_COLOR" in os.environ
            )

    def line(self, value, style=""):
        if self.console:
            self.console.print(Text(clean(value), style=style))
        else:
            print(textwrap.fill(self.plain_text(value), width=max(1, self.width)))

    def path(self, name, limit=None):
        limit = limit or max(22, self.width // 2 - 6)
        if len(name) <= limit:
            return name
        parts = name.split("/")
        tail = parts.pop()
        while parts and len(parts[-1]) + len(tail) + 3 <= limit:
            tail = parts.pop() + "/" + tail
        return "…/" + tail if parts else tail

    def title(self, value):
        if self.console:
            self.console.rule(Text(clean(value), style=ACCENT), style="cyan", align="left")
        else:
            self.line(value.upper())

    @contextmanager
    def busy(self, message):
        if self.console and self.console.is_interactive:
            with self.console.status(Text(message), spinner="dots", spinner_style="cyan") as progress:
                yield lambda label: progress.update(Text(label))
        else:
            yield lambda _: None

    def table(self, title, headings, rows, *, right=(), style=ACCENT, ratios=()):
        """Cells are literal text. Keep ANSI, Rich markup and links from tool output inert."""
        rows = [[item if isinstance(item, tuple) else cell(item) for item in row] for row in rows]
        if not rows:
            return
        if self.width < 50 and len(headings) > 2:
            self.table(
                title,
                (headings[0], "Details"),
                [
                    (row[0], "  ·  ".join(f"{key} {item[0]}" for key, item in zip(headings[1:], row[1:]) if item[0]))
                    for row in rows
                ],
                style=style,
            )
            return
        if not self.console:
            self.plain(title, headings, rows)
            return
        table = Table(
            title=Text(clean(title), style=style) if title else None,
            title_justify="left",
            box=box.ROUNDED,
            header_style="bold",
            border_style="dim cyan",
            expand=True,
            padding=(0, 0 if self.width < 60 else 1),
            show_lines=False,
        )
        for i, heading in enumerate(headings):
            table.add_column(
                Text(clean(heading)),
                justify="right" if i in right else "left",
                overflow="fold",
                ratio=ratios[i] if ratios else None,
            )
        for row in rows:
            table.add_row(*(Text(text, style=tone) for text, tone in row))
        self.console.print(table)

    def plain_text(self, value):
        text = clean(value)
        return text.encode("ascii", "replace").decode() if self.ascii else text

    def plain(self, title, headings, rows):
        # Minimal Python installations without Rich or pip still get aligned, wrapped columns.
        if title:
            self.line(title)
        lines = [[self.plain_text(h) for h in headings], *[[self.plain_text(item[0]) for item in row] for row in rows]]
        widths = [max(1, *map(len, col)) for col in zip(*lines)]
        while sum(widths) + 3 * (len(widths) - 1) > self.width and max(widths) > 1:
            widths[widths.index(max(widths))] -= 1
        for i, row in enumerate(lines):
            parts = [textwrap.wrap(text, width) or [""] for text, width in zip(row, widths)]
            for n in range(max(map(len, parts))):
                print(" | ".join((col[n] if n < len(col) else "").ljust(w) for col, w in zip(parts, widths)).rstrip())
            if i == 0:
                print("-+-".join("-" * w for w in widths))
