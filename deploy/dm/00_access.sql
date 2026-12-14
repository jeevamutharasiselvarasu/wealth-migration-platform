-- Access to the Data Migration database for the stable Data Migration pipelines. Run once in a connection to the Data Migration database as a Microsoft Entra
-- admin of the server, after replacing the two names in angle brackets. No passwords are kept here.
--
-- Data Factory (managed identity): the setup pipeline creates and replaces the Data Migration objects (dm_raw, dm_canon, dm_mirror,
-- dm_ops) and the run pipelines write data and run the generated procedures.
-- Data Migration platform login: reads everything (run log, counts, catalog, validation findings) and may INSERT into two tables only: the promotion gate and the wave waiver.

IF USER_ID(N'<adf_factory_name>') IS NULL
    CREATE USER [<adf_factory_name>] FROM EXTERNAL PROVIDER;
ALTER ROLE db_datareader ADD MEMBER [<adf_factory_name>];
ALTER ROLE db_datawriter ADD MEMBER [<adf_factory_name>];
ALTER ROLE db_ddladmin ADD MEMBER [<adf_factory_name>];
GRANT EXECUTE TO [<adf_factory_name>];
GO

-- The promotion gate table, created here so the platform's INSERT can be granted before the first setup run (same definition the
-- setup pipeline uses; it never drops it).
IF SCHEMA_ID(N'dm_ops') IS NULL EXEC(N'CREATE SCHEMA [dm_ops]');
GO
IF OBJECT_ID(N'dm_ops.dm_promotion_gate', N'U') IS NULL
    CREATE TABLE [dm_ops].[dm_promotion_gate] ([gate_id] bigint IDENTITY(1,1) NOT NULL PRIMARY KEY, [migration_id] nvarchar(64) NOT NULL,
        [batch_id] nvarchar(64) NOT NULL, [validation_run_id] nvarchar(64) NOT NULL, [signed_off_by] nvarchar(256) NOT NULL,
        [signed_off_utc] nvarchar(64) NOT NULL, [counts_json] nvarchar(max) NOT NULL, [written_utc] datetime2 NOT NULL DEFAULT SYSUTCDATETIME());
GO

-- The wave waiver table (an approved exception for a blocking check), created here for the same reason; also never dropped.
IF OBJECT_ID(N'dm_ops.dm_wave_waiver', N'U') IS NULL
    CREATE TABLE [dm_ops].[dm_wave_waiver] ([waiver_id] bigint IDENTITY(1,1) NOT NULL PRIMARY KEY, [migration_id] nvarchar(64) NOT NULL,
        [batch_id] nvarchar(64) NOT NULL, [entity] sysname NOT NULL, [check_name] nvarchar(64) NOT NULL, [table_name] nvarchar(256) NOT NULL,
        [field_name] nvarchar(512) NOT NULL, [reason] nvarchar(1000) NOT NULL, [approved_by] nvarchar(256) NOT NULL,
        [written_utc] datetime2 NOT NULL DEFAULT SYSUTCDATETIME());
GO

IF USER_ID(N'<dm_sql_login>') IS NULL
    CREATE USER [<dm_sql_login>] FOR LOGIN [<dm_sql_login>];
ALTER ROLE db_datareader ADD MEMBER [<dm_sql_login>];
GRANT INSERT ON [dm_ops].[dm_promotion_gate] TO [<dm_sql_login>];
GRANT INSERT ON [dm_ops].[dm_wave_waiver] TO [<dm_sql_login>];
GO
