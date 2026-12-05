-- Extensions needed by Nexus (runs once, on first container start).
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- Read-only role used by the Postgres MCP server (defense in depth on top of
-- postgres-mcp's restricted mode). Password is rotated via env in production.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_readonly') THEN
    CREATE ROLE nexus_readonly LOGIN PASSWORD 'nexus_readonly';
  END IF;
END $$;
GRANT CONNECT ON DATABASE nexus TO nexus_readonly;
GRANT USAGE ON SCHEMA public TO nexus_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO nexus_readonly;
