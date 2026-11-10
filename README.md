# MoneyThumb replacement (independent build)

Reads merchants' bank statement PDFs and produces MoneyThumb's analysis JSON, plus a balance check on every
statement.

- The task and the rules: `docs/STARTER.md`, `CLAUDE.md`
- The export's formats: `docs/EXPORT_SCHEMA.md`
- The order of work: `docs/PROMPTS.md`

The data is never in this repository. It lives in the folder named by the `MT_DATA` environment variable.
