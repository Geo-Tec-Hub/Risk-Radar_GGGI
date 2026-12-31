-- schema_national_expert_entry_addendum.sql
-- Added 2026-12-31 (client request, owner decision): EXPERTS ENTER THE
-- NATIONAL INDEX VALUE.
--
-- On the national Expert map an expert gives one H x E per division, sector
-- and hazard. A division's national H x E is the mean over the experts who
-- entered one; where nobody did, the one calculated from the provincial scores
-- is used. An administrator's national_override still wins over both.
-- Provincial entries, scores and maps never read this table.
--
-- 1. national_expert_entry IS APPEND-ONLY. A new value from the same person is
--    a new row; their current value is their newest row not undone. Undo marks
--    the newest row, which brings the one before it back, so the table is its
--    own history.
-- 2. pending_change accepts the two new kinds: like every expert entry
--    (NOTED-17), these wait for the provincial administrator's approval.
-- 3. A division scored nationally only by its experts' national value has no H
--    and no E. The national row may leave them empty; a provincial one may not.

BEGIN;

CREATE TABLE IF NOT EXISTS national_expert_entry (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ds_division_id  BIGINT NOT NULL REFERENCES ds_division(id) ON DELETE CASCADE,
    sector_id       BIGINT NOT NULL REFERENCES sector(id) ON DELETE CASCADE,
    subsector_id    BIGINT REFERENCES subsector(id) ON DELETE CASCADE,
    hazard_type_id  BIGINT NOT NULL REFERENCES hazard_type(id) ON DELETE CASCADE,
    year_start      INTEGER NOT NULL,
    year_end        INTEGER NOT NULL CHECK (year_end >= year_start),
    user_id         BIGINT NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    value           DOUBLE PRECISION NOT NULL CHECK (value BETWEEN 0 AND 1),
    note            TEXT NOT NULL CHECK (length(trim(note)) > 0),
    entered_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    undone_at       TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS national_expert_entry_current
    ON national_expert_entry (sector_id, hazard_type_id, year_start, year_end,
                              ds_division_id, user_id, id DESC)
    WHERE undone_at IS NULL;

COMMENT ON TABLE national_expert_entry IS
    'Experts'' H x E for one division on the national map (Expert and Final '
    'bases). Append-only: current = each person''s newest row not undone.';

ALTER TABLE pending_change DROP CONSTRAINT IF EXISTS pending_change_kind_check;
ALTER TABLE pending_change ADD CONSTRAINT pending_change_kind_check
    CHECK (kind IN ('assessment_save', 'assessment_remove', 'assessment_restore',
                    'import_load', 'batch_values',
                    'national_entry', 'national_entry_undo'));

ALTER TABLE vulnerability_result ALTER COLUMN hazard_index DROP NOT NULL;
ALTER TABLE vulnerability_result ALTER COLUMN exposure_index DROP NOT NULL;
ALTER TABLE vulnerability_result DROP CONSTRAINT IF EXISTS vulnerability_result_indices_present;
ALTER TABLE vulnerability_result ADD CONSTRAINT vulnerability_result_indices_present
    CHECK (index_scope = 'national'
           OR (hazard_index IS NOT NULL AND exposure_index IS NOT NULL));

COMMIT;
