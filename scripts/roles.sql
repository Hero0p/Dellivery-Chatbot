-- The limited role the app logs in as. Run as the owner, after schema.sql. Safe to re-run.
-- No password here: the repo is public. scripts/setup_db.py sets it from DATABASE_URL.

-- ==========================================
-- 1. THE ROLE
-- ==========================================
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ndr_app') THEN
        CREATE ROLE ndr_app LOGIN;
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO ndr_app', current_database());
END
$$;


-- ==========================================
-- 2. WHAT IT MAY DO
-- ==========================================
-- Use the tables, but never create, alter or drop anything.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM ndr_app;
GRANT USAGE ON SCHEMA public TO ndr_app;

-- Read, add and update rows. Nothing in the app deletes, so no DELETE anywhere.
GRANT SELECT, INSERT, UPDATE ON
    tenants, shipments, conversations, messages, tms_writes,
    opt_outs, brand_config, llm_calls
TO ndr_app;

-- The timeline is a record of what happened: insert and read only.
REVOKE UPDATE, DELETE, TRUNCATE ON timeline_events FROM ndr_app;
GRANT SELECT, INSERT ON timeline_events TO ndr_app;
