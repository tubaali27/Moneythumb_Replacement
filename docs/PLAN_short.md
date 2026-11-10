# MoneyThumb replacement - short plan

**Goal:** our own system that reads merchants' bank statement PDFs (3-4 statements or 1 asset report) and
produces the same JSON as MoneyThumb, at the lowest cost and with better checks.

## Approach
1. **Triage every PDF:** text PDF, scanned/image PDF, or converted PDF with broken text.
2. **Text PDFs:** our own reader (pdfplumber) copies the data exactly. Cost $0.
3. **Scanned PDFs:** PaddleOCR, free and on our own server; Tesseract as a second opinion on doubtful numbers.
   Both feed the same reader.
4. **Balance check on every statement:** opening + credits − debits = closing, line by line where a running
   balance is printed. Pass = correct; fail = flagged for review. A wrong number never passes silently.
5. **AI (Claude/Gemini, paid API only):** only to learn new layouts and for security/fraud checks on flagged
   statements. Private details are masked first. AI never generates amounts.
6. **Output:** MoneyThumb's JSON shape, so it saves to the same database record (backend team to confirm).

## Data link (verified)
R2 folders are named `<number>_<application_id>`, and `application_id` matches MoneyThumb's records
(98,474 records, May 2024 - Oct 2026). So PDFs and MoneyThumb results can be paired for training and testing.

## Free stack
pdfplumber, pypdfium2, pikepdf, OpenCV, PaddleOCR, Tesseract, scikit-learn, rapidfuzz, pandas, pydantic,
Presidio (masking). PyMuPDF is AGPL: needs a legal OK or replacement.

## Phases
0. Join the R2 folders with MoneyThumb records; keep a held-out test set.
1. Triage: measure the share of scanned PDFs.
2. Test the text reader on unseen applications.
3. Add the OCR path with balance checks.
4. Classify transactions (true revenue, transfers, MCA, NSF...).
5. Compute the 27 metrics and write the JSON.
6. AI and security layer for flagged items only.

## Cost (estimate)
- PaddleOCR as is: about **$50-100 a month** (one server plus a little AI).
- PaddleOCR trained on bank statements: the same **$50-100 a month**, plus **~$100-500 one-time**. Fewer
  statements go to review.
- One server handles 10x the current volume (~3,400 applications a month).

## Needed next
- Full R2 folder list.
- A batch of 100-300 applications (PDFs) for testing.
- From Chris: share of scanned statements, asset-report provider, MoneyThumb's monthly bill, AI data agreement.

Full detail: `README.md` in this pack.
