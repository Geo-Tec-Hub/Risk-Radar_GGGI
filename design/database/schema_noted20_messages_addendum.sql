-- schema_noted20_messages_addendum.sql
-- Added 2026-12-03 (client request NOTED-20, item 12).
-- (1) Messages from a provincial administrator to the super administrator, and the
-- super administrator's reply. Model handling stays with the super administrator.
BEGIN;

-- NOTED-20: the FINAL national map (expert score where a division has one,
-- otherwise the official score) is stored beside the official ('data') and
-- expert national maps, so it needs a source value of its own. It is used only
-- for index_scope = 'national' rows.
ALTER TYPE source_type ADD VALUE IF NOT EXISTS 'final';

CREATE TABLE IF NOT EXISTS admin_message (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    from_user_id BIGINT NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    province_id  SMALLINT REFERENCES province(id) ON DELETE SET NULL,
    subject      TEXT NOT NULL,
    body         TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    reply        TEXT,
    replied_by   BIGINT REFERENCES app_user(id) ON DELETE SET NULL,
    replied_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS admin_message_from_idx ON admin_message (from_user_id, created_at DESC);
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'riskradar_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON admin_message TO riskradar_app;
    END IF;
END $$;
COMMIT;
