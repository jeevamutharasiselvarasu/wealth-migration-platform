# Demo dataset

A synthetic acquired firm ("legacy") migrating into a neutral target. Everything here is generated, fictional and safe to share.

| Folder | What it is |
|---|---|
| `source/` | The legacy files as received: 12 files for 6 entities, deliberately awkward (several files per entity, different column names and date formats, code spellings, a CSV and an Excel workbook for transactions). |
| `reference/migration_notes.txt` | The business rules, written the way a person writes them. This is what rule inference reads. |
| `reference/crosswalks.xlsx` | Custodian and office lookups, referred to by the notes. |
| `vendor/vendor_return.csv` | What the vendor sends back after the platform sends it account numbers and branch codes. `X_REF_CD` is the rep ID. `vendor_request_expected.csv` is the file the platform should send. |
| `target_schema.json` | The demo target: 8 tables. |
| `expected/` | The answer key: what a correct migration loads, and `exceptions.csv` listing every row that must be reported and why. |

Regenerate with `python demo_data/generate.py` (deterministic, workbooks included). Walkthrough: `docs/DATA_MIGRATION_DEMO_WALKTHROUGH.md`.

## Built-in problems the migration must catch

- 2 accounts with an unapproved type code, 2 accounts whose client exists in neither client file.
- 3 accounts the vendor returns nothing for (migrated with a blank rep ID, reported).
- 1 model whose weights add up to 99.
- Transactions on accounts that are held back.
