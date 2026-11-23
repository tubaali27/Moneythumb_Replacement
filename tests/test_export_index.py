"""The export indexer, on made-up exports only."""

from __future__ import annotations

import copy
import csv
import json
import subprocess
import sys
from pathlib import Path

import pytest

from mt import export_index as ei
from mt import fake_export as fx
from mt.screen import FLAG, screen, shape

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def fake(tmp_path):
    return fx.build_fake_export(tmp_path / "statementdata.zip")


def index(zip_path: Path, tmp_path: Path) -> ei.Totals:
    return ei.build_index(zip_path, tmp_path / "out", REPO)


def test_totals_on_fake_export(fake, tmp_path):
    t = index(fake.path, tmp_path)
    assert t.members_read == 3 and t.members_skipped_test_months == 0
    assert t.records == 8
    assert dict(t.by_month) == {"2026-05": 4, "2026-06": 2, "2026-07_upto_2026-07-22": 2}
    assert t.error == 1 and t.error_message == 1
    assert t.no_accounts == 2
    assert t.data_not_string == t.data_not_json == 0
    assert t.missing_sections == t.extra_sections == 0
    assert t.bad_numbers_records == 0 and not t.bad_shapes
    assert not t.record_failures
    assert all(t.section_present[s] == 8 for s in fx.SECTION_ORDER)
    expected_accounts = sum(len(json.loads(r["data"])["accountslist"]["data"])
                            for recs in fake.records.values() for r in recs)
    assert t.accounts == expected_accounts > 0


def test_manifest_checked(fake, tmp_path):
    t = index(fake.path, tmp_path)
    assert t.manifest_lines == 3 and t.manifest_missing == 0
    assert t.manifest_count_match == t.manifest_size_match == t.manifest_sha_match == 3
    assert t.manifest_size_match_unzipped == 0


def test_index_file_one_row_per_record(fake, tmp_path):
    index(fake.path, tmp_path)
    with open(tmp_path / "out" / "export_index.tsv", encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    assert len(rows) == 8
    assert list(rows[0]) == ei.INDEX_COLUMNS
    ids = {r["application_id"] for recs in fake.records.values() for r in recs}
    assert {r["application_id"] for r in rows} == ids
    assert sum(r["part_month"] == "1" for r in rows) == 2
    assert {r["export_month"] for r in rows} == {"2026-05", "2026-06", "2026-07"}


def _changed_zip(fake, tmp_path, change) -> Path:
    """A copy of the fake export where `change(first record with accounts)` was applied."""
    months = [(name.split("statementdata_")[1].removesuffix(".jsonl.gz"), copy.deepcopy(recs))
              for name, recs in fake.records.items()]
    rec = months[0][1][0]
    original = rec["data"]
    data = json.loads(original)
    change(rec, data)
    if rec["data"] is original:  # the change edited the decoded data, not rec["data"] itself
        rec["data"] = json.dumps(data)
    return fx.write_export_zip(tmp_path / "changed.zip", months).path


def test_bad_number_counted_as_shape(fake, tmp_path):
    def change(rec, data):
        data["credittrans"]["data"][0]["amount"] = "$1,234.00"
        data["accountslist"]["data"][0]["#_credits"] = "12.5"

    t = index(_changed_zip(fake, tmp_path, change), tmp_path)
    assert t.bad_numbers_records == 1
    shapes = {s for (_, s) in t.bad_shapes}
    assert shapes == {"$9,999.99", "99.9"}  # shapes only, never the values


def test_missing_and_extra_sections(fake, tmp_path):
    def change(rec, data):
        del data["thumbprints"]
        data["newsection"] = {}

    t = index(_changed_zip(fake, tmp_path, change), tmp_path)
    assert t.missing_sections == 1 and t.extra_sections == 1
    assert t.section_present["thumbprints"] == 7


def test_data_not_json_and_not_string(fake, tmp_path):
    def change(rec, data):
        rec["data"] = {"not": "a string"}

    t = index(_changed_zip(fake, tmp_path, change), tmp_path)
    assert t.data_not_string == 1

    def change2(rec, data):
        rec["data"] = "{broken"

    t = index(_changed_zip(fake, tmp_path, change2), tmp_path)
    assert t.data_not_json == 1


def test_test_months_are_never_opened(tmp_path):
    """A member for Aug 2026 or later is counted as skipped and never read."""
    fake = fx.build_fake_export(tmp_path / "a.zip", months=("2026-07",), part_month=("2026-08", "2026-08-10"),
                                with_odd_records=False)
    t = index(fake.path, tmp_path)
    assert t.members_read == 1 and t.members_skipped_test_months == 1
    assert set(t.by_month) == {"2026-07"}


def test_output_inside_repo_refused(fake):
    with pytest.raises(ValueError):
        ei.build_index(fake.path, REPO / "work" / "index", REPO)
    with pytest.raises(ValueError):
        ei.check_out_dir(REPO, REPO)


def test_report_is_counts_only(fake, tmp_path):
    t = index(fake.path, tmp_path)
    lines = ei.report(t, 1.0)
    assert not any(FLAG.search(line) for line in lines)
    assert not any(r["application_id"] in "\n".join(lines) for recs in fake.records.values() for r in recs)


def test_command_end_to_end(fake, tmp_path):
    """The command prints screened totals; nothing from the records reaches the console."""
    out = tmp_path / "work" / "index"
    result = subprocess.run(
        [sys.executable, "-I", str(REPO / "tools" / "index_export.py"), "--zip", str(fake.path), "--out", str(out)],
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Records: 8" in result.stdout
    assert (out / "export_index.tsv").is_file()
    assert not FLAG.search(result.stdout)
    for recs in fake.records.values():
        for r in recs:
            assert r["application_id"] not in result.stdout


def test_command_missing_zip(tmp_path):
    result = subprocess.run(
        [sys.executable, "-I", str(REPO / "tools" / "index_export.py"), "--zip", str(tmp_path / "none.zip"),
         "--out", str(tmp_path / "o")],
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert result.returncode == 2 and "not found" in result.stdout


@pytest.mark.parametrize(
    "line, shown",
    [
        ("Records: 120", "Records: 120"),
        ("amount 1234.56", "W 9999.99"),
        ("account xxxx1234 ok", "W W9999 W"),
        ("Jun 1, 2026 $1,234.50", "W 9, 9999 $9,999.99"),
    ],
)
def test_screen(line, shown):
    assert screen(line) == shown


def test_shape():
    assert shape("ACH CREDIT 12") == "W W 99"


def test_final_test_run_reads_the_test_months(tmp_path):
    """Only the final run on the test laptop reads Aug 2026 and later, and only when asked."""
    fake = fx.build_fake_export(tmp_path / "a.zip", months=("2026-07",), part_month=("2026-08", "2026-08-10"),
                                with_odd_records=False)
    t = ei.build_index(fake.path, tmp_path / "out", REPO, final_run=True)
    assert t.members_read == 2 and t.members_skipped_test_months == 0
    assert {m[:7] for m in t.by_month} == {"2026-07", "2026-08"}


def test_compare_totals_reads_test_months_only_in_the_final_run(tmp_path):
    from mt import compare_totals as ct
    fake = fx.build_fake_export(tmp_path / "a.zip", months=("2026-07",), part_month=("2026-08", "2026-08-10"),
                                with_odd_records=False)
    ei.build_index(fake.path, tmp_path / "out", REPO, final_run=True)
    idx = tmp_path / "out" / "export_index.tsv"
    with open(idx, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    later = {r["application_id"] for r in rows if r["export_month"] >= "2026-08"}
    before = {r["application_id"] for r in rows if r["export_month"] < "2026-08"}
    apps = later - before
    assert apps
    assert ct.locate(idx, apps) == {}
    where = ct.locate(idx, apps, final_run=True)
    assert set(where) == apps
    assert ct.load_records(fake.path, where) == {}
    recs = ct.load_records(fake.path, where, final_run=True)
    assert set(recs) == apps and all(isinstance(v, dict) for v in recs.values())
