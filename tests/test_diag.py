"""Line masks keep shapes and general statement words only, never names, descriptions or amounts."""

from __future__ import annotations

import datetime as dt

import pdfgen
from mt import diag, reader
from mt.screen import FLAG


def line(*words_x: tuple[str, float]) -> reader.Line:
    return reader.Line([reader.Word(t, x - 5 * len(t), x, 100, 1) for t, x in words_x], 1, 100)


def test_mask_keeps_shapes_and_vocab_only():
    ln = line(("06/05", 60), ("ACME", 120), ("WIDGET", 160), ("CO", 180), ("Deposit", 230), ("1,234.56", 380),
              ("9,876.54", 550))
    m = diag.mask_line(ln, dt.date(2026, 6, 1), dt.date(2026, 6, 30))
    assert m == "D W* deposit@230 A@380 A@550"
    assert "ACME" not in m and "1,234" not in m and not FLAG.search(m)


def test_mask_numbers_become_shapes():
    ln = line(("Statement", 80), ("Period", 120), ("06/01/2026", 180), ("-", 190), ("06/30/2026", 250))
    assert diag.mask_line(ln, with_x=False) == "statement period 99/99/9999 W 99/99/9999"


def test_mask_on_made_up_pdf_has_no_private_text(tmp_path):
    spec = pdfgen.make_spec("columns", n=10, seed=1)
    lines, _ = reader.pdf_lines(pdfgen.write_pdf(spec, tmp_path / "a.pdf"))
    masks = {diag.mask_line(ln, spec.start, spec.end) for ln in lines}
    text = "\n".join(masks)
    assert not FLAG.search(text)
    for t in spec.txns:
        assert t.lines[0] not in text
    assert "MADE" not in text and spec.account_digits[-4:] not in text
    assert any(m.startswith("date@") for m in masks)  # the column header survives with positions
