# Data migration demo: plan

Branch: `feature/data-migration-demo`

## Goal

A neutral, firm-agnostic data-migration product demo for acquisition and migration scenarios. It shows how business logic written in ordinary documents (plain English, PDF, Excel) is inferred into governed transformation rules, with every rule traceable to the line it came from, and how the data then moves end to end into a target system. The contrast to show: a Fabric dataflow or pipeline needs hand-built steps; here the logic lives in a document and is inferred.

## Decisions (confirmed)

- Separate new target database (`dm_demo`) with a neutral schema. Run logs and workflow state stay in the existing app schema.
- Rule inference uses an LLM for free prose with line citations, with the existing regex inference as an offline fallback. Only field names and rule text go to the model, never record values.
- Push to the existing GitHub remote.

## Phases

1. **Rebrand.** Remove all firm and product-specific names from the UI, config, deploy SQL, Docker names and docs. Final grep check proves nothing is left.
2. **Demo dataset.** Six entities (Account, Advisor, Client, Household, Model, Transaction) generated from one script into `demo_data/`. Deliberately messy: several files per entity, different column names, date formats and code spellings, advisors from two systems, transactions as CSV and Excel, plus a vendor return file that supplies the rep ID.
3. **Business-rules document.** Plain English, written the way people talk. Example: take the account number and the advisor's branch code, send them to the vendor, and the vendor's returned column X is the rep ID.
4. **LLM rule inference with citations.** Structured proposals (entity, field, sources, steps, confidence), each stored with the exact source line, document and position. The UI shows "this rule came from this line."
5. **Richer transforms.** Vendor enrichment (export a file, ingest the return file, join back), multi-file joins, splits, code lookups, cross-entity derivations. A file need not land on exactly one entity.
6. **Streamlined UI.** One guided Migration page replaces the ten stages and most tabs: upload, analyze, review board (entities, mappings, rules with evidence, gaps) with approve-all-high-confidence, run, reconcile.
7. **Runs without Azure.** Local storage and local pipeline by default; Azure optional.
8. **Tests, Docker check, walkthrough, push.**

## Status

All phases are built on this branch: rebrand, dataset, rule inference with citations, execution engine, guided Migration page with name-based mapping proposals, `dm_demo` target load with read-back checks, and the walkthrough in `DATA_MIGRATION_DEMO_WALKTHROUGH.md`. The guided page runs without Azure. Not done: the old ten-stage flow and its pilot model are still present, and no live language model has been tried.

## Flow

Rules document + source files + vendor file -> rule inference with citations -> canonical model (six entities) -> transform engine (joins/splits/codes, vendor enrichment, derived fields) -> demo target database + run log.
