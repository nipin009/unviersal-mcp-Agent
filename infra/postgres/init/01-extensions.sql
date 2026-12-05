-- Extensions needed by Nexus (runs once, on first container start).
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Read-only role for the Postgres MCP server. It may ONLY read the `demo` schema (and any
-- schema you explicitly grant). It must never see app tables in `public` (users, audit_log,
-- checkpoints). Rotate the password in production.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_readonly') THEN
    CREATE ROLE nexus_readonly LOGIN PASSWORD 'nexus_readonly';
  END IF;
END $$;
GRANT CONNECT ON DATABASE nexus TO nexus_readonly;
REVOKE ALL ON SCHEMA public FROM nexus_readonly;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM nexus_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM nexus_readonly;
ALTER ROLE nexus_readonly SET default_transaction_read_only = on;
ALTER ROLE nexus_readonly SET statement_timeout = '15s';
