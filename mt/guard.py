"""Keep the test set away from every tool that builds, tunes or measures during development.

The test set (the 297 test applications' PDFs, MoneyThumb's answer key for them, Farwa's folder list and our
frozen final-run results) is used once, by tools/run_pipeline.py and tools/score_final.py only. Development
tools call ``refuse_test_set`` on every path they are given and stop if one lies in a test place.
"""

from __future__ import annotations

from pathlib import Path

# Folder names (under MT_DATA) that hold the test set or results made from it.
TEST_PLACES = (("raw", "test"), ("work", "mt_test_297"), ("work", "test_list"), ("work", "final_test"))


class TestSetRefused(ValueError):
    __test__ = False  # not a pytest test class
    pass


def is_test_place(path: Path | str) -> bool:
    parts = [p.lower() for p in Path(path).resolve().parts]
    return any(parts[i:i + len(place)] == list(place) for place in TEST_PLACES for i in range(len(parts)))


def refuse_test_set(*paths: Path | str | None) -> None:
    """Raise TestSetRefused if any path is, or is inside, a test place."""
    for p in paths:
        if p is not None and is_test_place(p):
            raise TestSetRefused("the test set is used only by the final run (RUNNING.md)")
