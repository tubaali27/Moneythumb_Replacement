"""Screen console output so data never reaches the screen or the chat (CLAUDE.md, data rule 2).

Any line that looks like it holds an amount (``\\d\\.\\d\\d``) or an account label (``xxxx\\d``) is shown only as
its shape: digits become ``9``, runs of letters become ``W``.
"""

from __future__ import annotations

import re
import sys
from typing import TextIO

FLAG = re.compile(r"\d\.\d\d|xxxx\d", re.IGNORECASE)
_DIGIT = re.compile(r"\d")
_WORD = re.compile(r"[^\W\d_]+")


def shape(text: str) -> str:
    """``Jun 1, 2026  $1,234.50`` -> ``W 9, 9999  $9,999.99``."""
    return _WORD.sub("W", _DIGIT.sub("9", text))


def screen(line: str) -> str:
    return shape(line) if FLAG.search(line) else line


def say(line: str = "", out: TextIO | None = None) -> None:
    """Print one line, screened. All console output of commands that read data goes through here."""
    print(screen(line), file=out or sys.stdout)
