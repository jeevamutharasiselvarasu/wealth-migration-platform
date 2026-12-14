# Data Migration data plane: stable pipelines, mirror, gated promotion

Agreed 2026-11-10. Source changes only change SQL; pipeline definitions never change. Nothing reaches the live tables until a
batch is validated, signed off and promoted.

## Path of the data

| Step | Where | What | Built by |
|---|---|---|---|
| Sample files | Blob `sample-raw/<firm>/` | discovery, mapping and rules work from these | analyst |
| Real data | Blob `raw/<firm>/` | the firm's files, same structure as the samples | firm |
| Raw | Data Migration DB `dm_raw.<mig>_<file>` | every file as received, all columns text, plus trace columns (migration, batch, run, source file, load time) | `PL_DM_Load_Raw_File` |
| Canonical | `dm_canon.<mig>_<Entity>` | one row per entity key, canonical column names | `usp_canon_<mig>_<Entity>` (generated) |
| Mirror | `dm_mirror.<mig>_<LiveTable>` | the live tables' columns, values as text, exactly what will be promoted | `usp_mirror_<mig>` (generated) |
| Landing | Target `dm_landing.<mig>_<LiveTable>` | the mirror, copied across databases | `PL_DM_Promote` |
| Live | Target `target.*` | MERGE from landing, all tables in one transaction | `usp_promote_<mig>` (generated) |

Azure SQL Database has no cross-database queries, so mirror → live is a Copy activity into Target's landing schema followed
by one transaction inside Target.

## Pipelines (stable; parameters MigrationId, MigrationSlug, BatchId)

- `PL_DM_Run`: checks the scope, loads the raw files, then runs one wave after another. Started by Data Migration through the service principal. Optional `Entities` reruns only those entities inside the latest batch.
- `PL_DM_Load_Raw`: loads the raw files (`dm_ops.dm_raw_files`), or only those the selected entities read.
- `PL_DM_Wave`: one wave (the entities at one dependency level, `dm_ops.dm_entity_registry`; none depends on another). Builds them in parallel (canonical, then mirror), then runs the blocking checks as SQL (`usp_validate_<mig>`, findings in `dm_ops.dm_validation_result` with failing row keys in `dm_validation_row_key`). A failed check, unless waived (`dm_wave_waiver`), fails the run before the next wave starts.
- `PL_DM_Load_Raw_File`, `PL_DM_Canonical_Entity`, `PL_DM_Canonical_To_Mirror`: one step each, logged.
- `PL_DM_Promote`: gate check, copy to landing, merge into live, record the result.
- `PL_DM_Setup_<mig>`: deploys this migration's SQL (the only pipeline that changes with the source).

Linked services (made by hand, managed identity): `LS_BLOB`, `LS_SQL_Target` (Data Migration DB), `LS_SQL_Live`.

## Flow in the platform

1. Stage 07: generate the package (stable pipelines + generated SQL, version = hash of the SQL).
2. Stage 08: open a pull request (branch `dm/<mig>-<version>`); approve and merge it in Data Migration (option b: the approver is recorded,
   the merge commit names them); publish in Data Factory Studio; run the setup pipeline; run the deployment check.
3. Stage 09: start a batch (refused unless the PR is merged, the deployment check passed and mapping validation passed).
4. Stage 10: target validation on the batch's canonical and mirror tables (row counts against the raw file, keys, required values,
   values fit the live types and lengths, reference lists, relationships); exceptions; sign-off. The sign-off writes the batch's
   mirror counts to `dm_ops.dm_promotion_gate` (the only table Data Migration writes). Then "Promote to live" starts `PL_DM_Promote`,
   which refuses if the mirror no longer matches the signed-off counts.

## Deployment check (read-only)

Data Migration DB version and objects match the package; Target landing version matches; every live table and column the batch writes
exists; every NOT NULL live column has an approved mapping. Data Migration never creates or alters live tables.

## Telemetry

`dm_ops.dm_pipeline_run` (one row per run), `dm_run_log` (one row per step), `dm_table_counts` (rows per layer and table),
`dm_promotion_gate`, `dm_promotion_log`; Target `dm_landing.dm_promotion_result` (inserted/updated per live table).
Data Factory's own run and activity history is read through the service principal and shown next to them.

## Access

`deploy/dm/00_access.sql` (Data Migration DB) and `deploy/target_db/02_access.sql` (Target): Data Factory's managed identity deploys
and writes; the Data Migration login reads, plus INSERT on the gate table only.
