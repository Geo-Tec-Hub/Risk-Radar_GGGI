-- schema_national_override_history_addendum.sql
-- Added 2026-12-31 (client request, owner decision): UNDO FOR THE NATIONAL H x E.
-- Run after schema_national_override_addendum.sql.
--
-- national_override holds only the current value of a division, so a wrong
-- entry destroyed the one before it. Every save or removal now first records
-- here what it replaces. Undo restores the newest record not yet undone and
-- marks it; the row is kept, so the trail of changes stays complete.
--
-- prev_value NULL means there was no override before: undoing that change goes
-- back to the calculated H x E. Changes made before this table existed were
-- never recorded and cannot be undone.

BEGIN;

CREATE TABLE IF NOT EXISTS national_override_history (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ds_division_id  BIGINT NOT NULL REFERENCES ds_division(id) ON DELETE CASCADE,
    sector_id       BIGINT NOT NULL REFERENCES sector(id) ON DELETE CASCADE,
    subsector_id    BIGINT REFERENCES subsector(id) ON DELETE CASCADE,
    hazard_type_id  BIGINT NOT NULL REFERENCES hazard_type(id) ON DELETE CASCADE,
    year_start      INTEGER NOT NULL,
    year_end        INTEGER NOT NULL CHECK (year_end >= year_start),
    prev_value      DOUBLE PRECISION CHECK (prev_value BETWEEN 0 AND 1),
    prev_note       TEXT,
    prev_set_by     BIGINT REFERENCES app_user(id) ON DELETE SET NULL,
    prev_set_at     TIMESTAMPTZ,
    changed_by      BIGINT REFERENCES app_user(id) ON DELETE SET NULL,
    changed_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    undone_by       BIGINT REFERENCES app_user(id) ON DELETE SET NULL,
    undone_at       TIMESTAMPTZ,
    CONSTRAINT national_override_history_prev_complete
        CHECK ((prev_value IS NULL) = (prev_note IS NULL)
           AND (prev_value IS NULL) = (prev_set_at IS NULL))
);

CREATE INDEX IF NOT EXISTS national_override_history_open
    ON national_override_history (ds_division_id, sector_id, hazard_type_id,
                                  year_start, year_end, id DESC)
    WHERE undone_at IS NULL;

COMMENT ON TABLE national_override_history IS
    'What each change to national_override replaced, so an administrator can '
    'undo it. prev_value NULL = the calculated H x E was in use.';

COMMIT;
