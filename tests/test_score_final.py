"""The final-run grader, on made-up exports and made-up outputs only."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

from mt import fake_export as fx
from mt import score_final as sf
from mt.screen import FLAG

REPO = Path(__file__).resolve().parents[1]


def _setup(tmp_path: Path, change=None, skip: tuple[int, ...] = ()):
    """A made-up answer key (Aug + part Sep), our files = the same data after `change(i, data)`."""
    fake = fx.build_fake_export(tmp_path / "key.zip", months=("2026-08",), part_month=("2026-09", "2026-09-20"),
                                with_odd_records=False)
    recs = [r for rs in fake.records.values() for r in rs]
    folders = [f"{100 + i}_{r['application_id']}" for i, r in enumerate(recs)]
    ours = tmp_path / "ours"
    ours.mkdir()
    for i, (f, r) in enumerate(zip(folders, recs)):
        if i in skip:
            continue
        data = json.loads(r["data"])
        if change:
            change(i, data)
        (ours / f"{f}.json").write_text(json.dumps({"application_id": r["application_id"], "folder": f,
                                                    "data": data}), encoding="utf-8")
    lst = tmp_path / "list.txt"
    lst.write_text("".join(f"{f}/\n" for f in folders), encoding="utf-8")
    return fake, ours, lst, recs


def _score(tmp_path, **kw) -> sf.Score:
    fake, ours, lst, _ = _setup(tmp_path, **kw)
    return sf.score(ours, fake.path, lst)


def test_same_output_is_equal_everywhere(tmp_path):
    s = _score(tmp_path)
    assert s.listed == s.ours_found == s.theirs_found == s.fully_read == 4
    assert all(s.equal[sec] == 4 and s.equal_fully_read[sec] == 4 for sec in sf.SECTIONS)
    assert all(s.rows_ours[sec] == s.rows_theirs[sec] == s.rows_common[sec] for sec in sf.SECTIONS)
    assert s.rows_theirs["credittrans"] > 0 and s.rows_theirs["mcatrans"] > 0


def test_format_differences_the_rule_allows(tmp_path):
    def change(i, data):
        for sec in (*sf.DATE_AND_AMOUNT, "mcatrans"):
            rows = data[sec]["data"]
            for n, r in enumerate(rows):
                r["amount"] = r["amount"] + "0"  # "123.40" -> "123.400"; ".45" -> ".450"
                r["DT_RowId"], r["id"], r["accountidx"] = f"x{n}", str(900 + n), "7"
                if "matches" in r:
                    r["matches"] = "something"
                if sec == "mcatrans":
                    r["lender"] = "  " + r["lender"].lower().replace(" ", "   ") + " "
            rows.reverse()
        for r in data["accountslist"]["data"]:
            r["account"] = r["account"][-4:]  # "xxxx1234" -> "1234"
            r["start_date"] = r["start_date"].replace(" 1,", " 01,")  # "Jun 1, 2026" -> "Jun 01, 2026"
        for r in data["dailybalance"]["data"]:
            for k, v in list(r.items()):
                if v is None:
                    r[k] = ""  # null = empty string
        data["metrics"]["metricdata"] = [[m[0], m[1].rstrip("%") if m[1].endswith("%") else m[1], m[2]]
                                         for m in reversed(data["metrics"]["metricdata"])]

    s = _score(tmp_path, change=change)
    assert all(s.equal[sec] == 4 for sec in sf.SECTIONS), {k: s.equal[k] for k in sf.SECTIONS}


def test_lender_name_form():
    assert sf.lender("  Some  Lender 12 ") == sf.lender("SOME LENDER 34") == "SOME LENDER 00"
    assert sf.last4("xxxx1234") == sf.last4("1234") == "1234" and sf.last4("unknown") == ""


def test_a_different_lender_name_is_not_equal(tmp_path):
    def change(i, data):
        if i == 0:
            data["mcatrans"]["data"][0]["lender"] += " X"

    s = _score(tmp_path, change=change)
    assert s.equal["mcatrans"] == 3


def test_one_changed_amount_fails_only_its_section(tmp_path):
    def change(i, data):
        if i == 1:
            r = data["credittrans"]["data"][0]
            r["amount"] = str(sf.norm(r["amount"]) + 1)

    s = _score(tmp_path, change=change)
    assert s.equal["credittrans"] == 3
    assert all(s.equal[sec] == 4 for sec in sf.SECTIONS if sec != "credittrans")
    assert s.rows_common["credittrans"] == s.rows_theirs["credittrans"] - 1


def test_rows_are_a_multiset(tmp_path):
    def change(i, data):
        if i == 0:
            rows = data["xferitrans"]["data"]
            rows.append(copy.deepcopy(rows[0]))

    s = _score(tmp_path, change=change)
    assert s.equal["xferitrans"] == 3


def test_whole_row_sections_compare_every_column(tmp_path):
    def change(i, data):
        if i == 2:
            data["monthlynegativedays"]["data"][0]["combined_total_count"] = "99"

    s = _score(tmp_path, change=change)
    assert s.equal["monthlynegativedays"] == 3


def test_accountslist_compares_only_its_key_fields(tmp_path):
    def change(i, data):
        if i == 0:
            data["accountslist"]["data"][0]["avg_balance"] = "1"  # not in the key
        if i == 1:
            data["accountslist"]["data"][0]["total_debits"] = "-" + data["accountslist"]["data"][0]["total_debits"]

    s = _score(tmp_path, change=change)
    assert s.equal["accountslist"] == 3


def test_missing_output_counts_as_not_equal_and_the_denominator_stays(tmp_path):
    def change(i, data):
        if i == 0:
            del data["nsftrans"]

    s = _score(tmp_path, change=change, skip=(3,))
    assert s.listed == 4 and s.ours_found == 3
    assert s.equal["nsftrans"] == 2
    assert s.equal["credittrans"] == 3


def test_fully_read_column(tmp_path):
    def change(i, data):
        if i == 0:
            data["_metadata"]["someTransactionsExcludedDueToValidationFailures"] = True
        if i == 1:
            data["credittrans"]["data"].pop()

    s = _score(tmp_path, change=change)
    assert s.fully_read == 3
    assert s.equal["credittrans"] == 3 and s.equal_fully_read["credittrans"] == 2
    assert s.equal["metrics"] == 4 and s.equal_fully_read["metrics"] == 3


def test_fully_read_ignores_parts_that_are_not_statements():
    """As mt.pipeline writes it: an application form among the PDFs sets the 'excluded' flag with only this
    warning; the statements themselves all passed."""
    def meta(excluded, missing, warnings):
        return {"_metadata": {"someTransactionsExcludedDueToValidationFailures": excluded,
                              "missingBalanceData": missing, "warnings": warnings}}

    assert sf.fully_read(meta(True, False, ["statement_not_used_not_statement"]))
    assert sf.fully_read(meta(False, False, []))
    assert not sf.fully_read(meta(True, False, ["statement_not_used_not_statement",
                                                "statement_not_used_balance_mismatch"]))
    assert not sf.fully_read(meta(True, False, ["pdf_not_read"]))
    assert not sf.fully_read(meta(True, True, ["no_statement_passed_the_balance_check"]))
    assert not sf.fully_read({})


def test_latest_record_wins_and_error_records_are_skipped(tmp_path):
    fake = fx.build_fake_export(tmp_path / "a.zip", months=("2026-08",), part_month=None, records_per_month=2,
                                with_odd_records=False)
    first, second = [r for rs in fake.records.values() for r in rs]
    newer = dict(second, application_id=first["application_id"])  # a later record for the first application
    broken = dict(first, error=True, data="{}")  # later still, but with an error: skipped
    zip_path = fx.write_export_zip(tmp_path / "key.zip", [("2026-08", [first]), ("2026-09", [newer, broken])]).path
    folder = f"1_{first['application_id']}"
    lst = tmp_path / "list.txt"
    lst.write_text(folder + "/\n", encoding="utf-8")
    for name, rec in (("old", first), ("new", newer)):
        d = tmp_path / name
        d.mkdir()
        (d / f"{folder}.json").write_text(json.dumps({"data": json.loads(rec["data"])}), encoding="utf-8")
    s_new = sf.score(tmp_path / "new", zip_path, lst)
    s_old = sf.score(tmp_path / "old", zip_path, lst)
    assert s_new.theirs_skipped_error == 1 and s_new.theirs_found == 1
    assert s_new.equal["credittrans"] == 1 and s_old.equal["credittrans"] == 0


def test_command_prints_counts_only(tmp_path):
    fake, ours, lst, recs = _setup(tmp_path)
    log = tmp_path / "pipeline.txt"
    log.write_text("Applications: 4   PDFs: 9\nStatements: passed 10, failed the balance check 2, not read 1\n",
                   encoding="utf-8")
    r = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "score_final.py"), "--ours", str(ours),
                        "--zip", str(fake.path), "--list", str(lst), "--pipeline-log", str(log),
                        "--note", "grader fixed once"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Balance check (statements): passed 10, failed 2, not checked 1" in r.stdout
    assert "Fully read applications (every statement passed the balance check): 4 of 4" in r.stdout
    assert "credittrans" in r.stdout and "Note: grader fixed once" in r.stdout
    assert not FLAG.search(r.stdout)
    for rec in recs:
        assert rec["application_id"] not in r.stdout


def test_command_missing_input(tmp_path):
    r = subprocess.run([sys.executable, "-I", str(REPO / "tools" / "score_final.py"), "--ours", str(tmp_path),
                        "--zip", str(tmp_path / "none.zip"), "--list", str(tmp_path / "none.txt")],
                       cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 2 and "not found" in r.stdout


def test_pipeline_totals_saved_by_powershell_are_read(tmp_path):
    text = "Applications: 4\r\nStatements: passed 7, failed the balance check 1, not read 2\r\n"
    for enc in ("utf-16", "utf-8"):
        log = tmp_path / f"log_{enc}.txt"
        log.write_bytes(text.encode(enc))
        assert sf.read_statement_totals(log) == {"passed": 7, "failed": 1, "not checked": 2}, enc
