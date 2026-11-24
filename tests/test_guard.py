"""The test set is refused by every development tool (made-up files only)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from mt import fake_export as fx
from mt.guard import TestSetRefused, is_test_place, refuse_test_set

REPO = Path(__file__).resolve().parents[1]


def _tool(name: str, *args, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(REPO / "tools" / name), *map(str, args)],
                          cwd=cwd, capture_output=True, text=True)


def test_test_places(tmp_path):
    assert is_test_place(tmp_path / "raw" / "test")
    assert is_test_place(tmp_path / "raw" / "test" / "1_abc" / "a.pdf")
    assert is_test_place(tmp_path / "work" / "mt_test_297" / "x.zip")
    assert is_test_place(tmp_path / "work" / "test_list")
    assert is_test_place(tmp_path / "work" / "final_test" / "out")
    assert is_test_place(tmp_path / "raw" / "r2_dev" / ".." / "test" / "x")
    assert not is_test_place(tmp_path / "raw" / "r2_dev")
    assert not is_test_place(tmp_path / "raw" / "testing")
    assert not is_test_place(tmp_path / "work" / "index")
    refuse_test_set(None, tmp_path / "raw" / "r2_dev")
    with pytest.raises(TestSetRefused):
        refuse_test_set(tmp_path / "raw" / "r2_dev", tmp_path / "raw" / "test")


def test_export_tools_refuse_the_answer_key(tmp_path):
    key = tmp_path / "work" / "mt_test_297"
    key.mkdir(parents=True)
    fake = fx.build_fake_export(key / "export.zip")
    for tool, args in (("extract_labels.py", ["--zip", fake.path, "--out", tmp_path / "labels"]),
                       ("compare_export.py", ["--zip", fake.path, "--month", "2026-05"])):
        r = _tool(tool, *args, cwd=tmp_path)
        assert r.returncode == 2 and "Refused" in r.stdout, tool
    assert not (tmp_path / "labels").exists()


def test_reader_and_training_tools_refuse_test_paths(tmp_path):
    test_pdfs = tmp_path / "raw" / "test"
    (test_pdfs / "raw" / "r2_dev").mkdir(parents=True)
    cases = (("reader_eval.py", ["--data", test_pdfs]),
             ("reader_eval.py", ["--data", tmp_path, "--out", tmp_path / "work" / "final_test"]),
             ("reader_diag.py", ["--data", test_pdfs]),
             ("train_categories.py", ["--labels", tmp_path / "work" / "test_list" / "t.tsv.gz",
                                      "--models", tmp_path / "models"]))
    for tool, args in cases:
        r = _tool(tool, *args, cwd=tmp_path)
        assert r.returncode == 2 and "Refused" in r.stdout, (tool, args)


def test_reader_eval_refuses_a_listed_folder_in_the_test_set(tmp_path):
    from mt.reader_eval import evaluate
    data = tmp_path / "data"
    (data / "raw" / "r2_dev").mkdir(parents=True)
    (data / "raw" / "test" / "1_abc").mkdir(parents=True)
    (data / "work" / "index").mkdir(parents=True)
    (data / "work" / "index" / "batch_dev.txt").write_text("../test/1_abc/\n", encoding="utf-8")
    with pytest.raises(TestSetRefused):
        evaluate(data, tmp_path / "out", REPO, workers=1)
