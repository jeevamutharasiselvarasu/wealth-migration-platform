-- The platform's own tables (users, approvals, mappings, events, packages) in the Data Migration database, schema dm_app, apart from the
-- data-plane schemas (dm_raw, dm_canon, dm_mirror, dm_ops, dm_ref). Run once in a connection to the Data Migration database as
-- the server admin, after replacing the password in angle brackets. Do not commit the real password.
--
-- dm_app_user is a contained database user whose default schema is dm_app: the app's unqualified table names land there.
-- It may create tables and read and write them in dm_app only. Its connection string goes into the app's settings as
--   DATABASE_URL=mssql://dm_app_user:<password>@<server>.database.windows.net:1433/<Data Migration database>
-- (URL-encode special characters of the password).

IF SCHEMA_ID(N'dm_app') IS NULL EXEC(N'CREATE SCHEMA [dm_app]');
GO

IF USER_ID(N'dm_app_user') IS NULL
    CREATE USER [dm_app_user] WITH PASSWORD = N'<strong password>', DEFAULT_SCHEMA = [dm_app];
ELSE
    ALTER USER [dm_app_user] WITH DEFAULT_SCHEMA = [dm_app];
GO

GRANT CREATE TABLE TO [dm_app_user];
GRANT ALTER, SELECT, INSERT, UPDATE, DELETE, REFERENCES ON SCHEMA::[dm_app] TO [dm_app_user];
GO
