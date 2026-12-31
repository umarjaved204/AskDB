-- The database for the user's own CSV files, with two roles that cannot reach Chinook.
-- Does nothing unless both import passwords are set. Safe to run again: it deletes no data.
\set ON_ERROR_STOP on
\set writer_password ''
\set reader_password ''
\getenv writer_password IMPORT_WRITER_DB_PASSWORD
\getenv reader_password IMPORT_READONLY_DB_PASSWORD
SELECT :'writer_password' <> '' AND :'reader_password' <> '' AS import_ready \gset
\if :import_ready

SELECT 'CREATE ROLE ' || name || ' LOGIN'
FROM unnest(ARRAY['askdb_import_writer', 'askdb_import_readonly']) AS name
WHERE name NOT IN (SELECT rolname FROM pg_roles) \gexec
ALTER ROLE askdb_import_writer PASSWORD :'writer_password';
ALTER ROLE askdb_import_readonly PASSWORD :'reader_password';
ALTER ROLE askdb_import_readonly SET default_transaction_read_only = on;

SELECT 'CREATE DATABASE imported'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'imported') \gexec

-- Every role gets CONNECT and TEMP by default, also on the databases that PostgreSQL itself makes.
REVOKE ALL ON DATABASE chinook, imported, postgres, template1 FROM PUBLIC;
GRANT CONNECT, CREATE ON DATABASE imported TO askdb_import_writer;
GRANT CONNECT ON DATABASE imported TO askdb_import_readonly;

\connect imported
-- The writer owns the schema, so that an import can replace it as a whole.
ALTER SCHEMA public OWNER TO askdb_import_writer;
GRANT USAGE ON SCHEMA public TO askdb_import_readonly;
-- What the writer creates later is readable at once.
ALTER DEFAULT PRIVILEGES FOR ROLE askdb_import_writer GRANT USAGE ON SCHEMAS TO askdb_import_readonly;
ALTER DEFAULT PRIVILEGES FOR ROLE askdb_import_writer GRANT SELECT ON TABLES TO askdb_import_readonly;

\else
\echo 'CSV import is not set up: it needs both import passwords in .env.'
\endif
