# MoneyThumb export: structure and field names

**From:** Person 1 · **Date:** 3 November 2026

**No data in this file.** It holds only zip member names, keys and field names, read by script from 300 records of one month. Values were never printed. Field names that contain account numbers are shown only as digit-masked patterns (`9` = any digit).

## Answers to your four questions

**1. Zip member names and top-level keys.**
- The zip holds **31 members**, all inside a folder `statementdata/`:
  - `statementdata/MANIFEST.tsv`;
  - `statementdata/statementdata_2024-05.jsonl.gz` ... `statementdata/statementdata_2026-09.jsonl.gz`;
  - the last one, a part month, is `statementdata/statementdata_2026-10_upto_2026-10-22.jsonl.gz`.
- Each line is one record. **Top-level keys:** `_id`, `appid`, `application_id`, `appnumber`, `data`, `error`, `error_message`, `id`, `owner`.
- `data` is **JSON stored as a string** (all 300 records checked). Decode it with `json.loads`.
- `application_id` sits **after** `data` on the line, so it comes at the end of a long line. `mt_figures` relies on this.

**2. Splits use the export file's month** (from the member name: `export_month` in `export_index.py`), not the statement dates. The counts in TEAM.md (82,396 / 5,599 / 7,914) are by file month.

**3. `accountslist` field names:** listed below, all 110 row fields.

**4. Size:** agreed. Commit only the generator script, and build the fake zip inside the tests (`tmp_path`) each time. Nothing over 1 MB, and no binary fixture in git.

## Formats (your four open guesses)

These were checked on 300 records, with digits masked (`9` = one or more digits). No values were read out.

**1. `MANIFEST.tsv`**
- No header. 30 lines, one per monthly member.
- 4 tab-separated columns: `month` (e.g. `2024-05`, last one `2026-10_upto_2026-10-22`), `record count`, `byte size`, `sha256` (64 hex characters).

**2. Dates** (they differ by section):
- **Transaction sections** (`credittrans`, `truecredittrans`, `untruecredittrans`, `xferitrans`, `xferotrans`, `mcatrans`, `nsftrans`, `overtrans`, `returnedtrans`, `reptrans`, `largetrans`), `dailybalance.date`, `dailycashflow.date` and `thumbprints.end_date`: **ISO `2026-06-01`**.
- `accountslist.start_date` / `ending_date`: **`Jun 1, 2026`** (3-letter month, no leading zero on the day).
- `monthlycashflow.month`, `monthlymca.month`, `monthlynegativedays.month` and `monthlyrecovery.month`: **`June 2026`** (full month name).

**3. Numbers are strings, plain decimals,** with **no `$` and no thousands commas**.
- Transaction `amount`: e.g. `"1234.56"`. Debit sections such as `xferotrans` are **negative**: `"-1234.56"`.
- A leading zero is dropped: `".45"`, `"-.45"`.
- accountslist money fields (`starting_balance`, `total_credits`, `true_credits` ...): the same format, and can be negative.
- Counts (`#_credits` ...): integer strings, e.g. `"12"`. Percentages: `"12%"` or `""`.
- `dailybalance` `<acct>_balance`: the same decimal strings, or `""`, or `null`.
- Section `total` values and a few display fields may use a `"$1,234.00"` style instead; transaction and accountslist fields follow the plain format above.

**4. Shape of `columns`, `labels` and `total`** (in every table section):
- `columns`: a list of `{"data": <field>, "name": <field>}`, one per visible column (e.g. 8 for `credittrans`, 109 for `accountslist`; daily and monthly tables have 3 for one account, 5 for two).
- `labels`: a list of `{"label": <display text>, "name": <field>}`, the same length as `columns`.
- `total`: a string.
- `metrics.metricdata`: a **list of 27 rows, each a list of 3 strings**: `[metric name, value, second value or text]`. Values follow the number formats above, or `"12%"`, or text.

## `data`: 21 sections

Every section except `_metadata` and `metrics` is a dict with the keys **`columns`, `data`, `labels`, `total`**. The rows are in `data` (a list of dicts).

| Section | Row fields |
|---|---|
| `credittrans`, `truecredittrans`, `untruecredittrans`, `nsftrans`, `overtrans`, `reptrans`, `returnedtrans` | `DT_RowId`, `accountidx`, `amount`, `date`, `description`, `id`, `memo`, `number`, `type` |
| `xferitrans`, `xferotrans` | the same + `matches` |
| `mcatrans` | the same + `lender` |
| `largetrans` | `DT_RowId`, `account`, `amount`, `checkNumber`, `date`, `description`, `memo`, `type` |
| `monthlymca` | `DT_RowId`, `account`, `deposit_dates`, `deposit_total`, `latest_withdrawal_amount`, `lender`, `month`, `withdrawal_count`, `withdrawal_total`, `work_days` |
| `monthlyrecovery` | `DT_RowId`, `account`, `company`, `deposit_dates`, `deposit_total`, `month`, `withdrawal_count`, `withdrawal_total`, `work_days` |
| `thumbprints` | `DT_RowId`, `account`, `contributing_factors`, `end_date`, `thumbprint_score` |
| `_metadata` | (not a table) `missingBalanceData`, `numFileConversionsInProgress`, `someTransactionsExcludedDueToValidationFailures`, `warnings` |
| `metrics` | (not a table) one key, `metricdata`. Its inner shape is not listed here; ask if you need it |

**Wide sections: one column per account.** Field names are built from the account label, so only patterns are shown:

| Section | Fields |
|---|---|
| `dailybalance` | `date`, `DT_RowId`, then per account `<acct>_balance` and `<acct>_true_balance` |
| `dailycashflow` | `date`, `DT_RowId`, then per account `<acct>_cash_flow` and `<acct>_true_cash_flow` |
| `monthlycashflow` | `month`, `DT_RowId`, then per account `<acct>_cash_flow`, `<acct>_true_cash_flow` (rows have no `date` key) |
| `monthlynegativedays` | `month`, `DT_RowId`, `combined_total_count`, `combined_weekdays_with_negative_balance`, then per account `<acct>_total_count`, `<acct>_true_total_count`, `<acct>_weekdays_with_negative_balance`, `<acct>_weekdays_with_true_negative_balance` |

`<acct>` patterns seen, most common first:
- `xxxx9999` (masked last 4);
- `9999`;
- `9xxx9999`;
- `99` / `9`;
- `unknown`;
- rarely `xxxxx999` or `xxxx9loc`.

In the fake export, use made-up labels such as `xxxx1234` and `xxxx5678`.

## `accountslist`: 110 row fields (one row per account per statement)

`#_atm_withdrawals`, `#_construction_debits`, `#_credits`, `#_debits`, `#_debt_collector`, `#_factoring`, `#_healthcare_claims`, `#_incoming_transfers`, `#_insurance`, `#_investments`, `#_mca's`, `#_mca_loan_payments`, `#_mobile_payment_debit`, `#_mobile_payments`, `#_nefarious_transactions`, `#_nefarious_withdrawals`, `#_non-true_credits`, `#_non-true_debits`, `#_nondescript_revenue_transactions`, `#_nsf's`, `#_od's`, `#_of_mca_positions`, `#_of_other_debits`, `#_of_returns`, `#_other_credits`, `#_other_financing_transactions`, `#_outgoing_transfers`, `#_payment_processor_transactions`, `#_payroll`, `#_stops`, `#_tolls`, `#_transfers`, `#_true_credits`, `#_true_debits`, `DT_RowId`, `account`, `account_owner`, `accountidx`, `avg_balance`, `avg_true_balance`, `balance_match`, `bank_address`, `bank_city`, `bank_name`, `bank_state`, `bank_zipcode`, `days_neg`, `days_w/_returns`, `ending_balance`, `ending_date`, `factoring_total`, `fdic_bank_name`, `file_previously_seen`, `fraud_score`, `healthcare_claims_total`, `incoming_transfers_total`, `investments_total`, `low_days`, `mca_credits`, `mca_credits_net_returns`, `mca_debits`, `mca_deposit_dates`, `mca_withhold_percent`, `mcas_with_deposits`, `min_balance`, `mobile_payments_total`, `month_gap`, `nefarious_transactions_total`, `net_cashflow`, `non-true_credits`, `non-true_debits`, `number_of_non-mca_loan_transactions`, `other_credits`, `other_financing_transactions_total`, `outgoing_transfers_total`, `payroll_total`, `reconciled`, `recovery_credits`, `recovery_debits`, `start_date`, `starting_balance`, `statement_id`, `statement_month`, `statement_month_#`, `statement_month_#_and_name`, `statement_month_name_and_year`, `statement_year`, `thumbprint_score`, `tolls_total`, `total_atm_withdrawals`, `total_construction_debits`, `total_credits`, `total_debits`, `total_debt_collector`, `total_insurance`, `total_mca_loan_payments`, `total_mobile_payment_debit`, `total_nefarious_withdrawal`, `total_non-mca_loans`, `total_nondescript_revenue`, `total_nsf's`, `total_other_debits`, `total_overdraft_amount`, `total_payment_processor_transactions`, `total_returns`, `transfers_total`, `true_credits`, `true_debits`, `true_expenses`, `true_profit`

Note for B1: the category labels for each transaction come from **which section it appears in**:
- `truecredittrans` / `untruecredittrans`: true or untrue credit;
- `xferitrans` / `xferotrans`: transfers in and out;
- `mcatrans`: MCA, with `lender`;
- `nsftrans`, `overtrans`, `returnedtrans`.

How rows link to `credittrans` (by `id`, or by `accountidx` + `date` + `amount`) is **not yet verified**. Person 1 can check it by counts on the real export when you need it. The `accountslist` category totals (`total_*`, `#_*`) let you check your counts per statement.
