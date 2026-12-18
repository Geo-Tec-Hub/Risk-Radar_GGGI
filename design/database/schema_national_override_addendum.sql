-- schema_national_override_addendum.sql
-- Added 2026-12-17 (client NOTED-22/23 item 4, owner decision).
--
-- AN ADMINISTRATOR'S H x E FOR THE NATIONAL MAP ONLY.
--
-- The national map is each division's provincial H x E rescaled across the
-- whole country (engine/national.py). The client found that for some scopes
-- (e.g. Human Settlements flood) the result does not match earlier findings,
-- and asked to set H x E directly for the national map WITHOUT touching the
-- provincial maps or their calculations. A row here replaces one division's
-- H x E in the national computation (Expert and Final bases) and nowhere else:
-- the provincial result rows are never read from or written to this table.
-- The national rescale then runs as before, so an override that becomes the
-- new national minimum or maximum moves the other divisions' national scores.
-- A reason is required; the division panel shows that the value was set.

BEGIN;

CREATE TABLE IF NOT EXISTS national_override (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ds_division_id  BIGINT NOT NULL REFERENCES ds_division(id) ON DELETE CASCADE,
    sector_id       BIGINT NOT NULL REFERENCES sector(id) ON DELETE CASCADE,
    subsector_id    BIGINT REFERENCES subsector(id) ON DELETE CASCADE,
    hazard_type_id  BIGINT NOT NULL REFERENCES hazard_type(id) ON DELETE CASCADE,
    year_start      INTEGER NOT NULL,
    year_end        INTEGER NOT NULL CHECK (year_end >= year_start),
    raw_product     DOUBLE PRECISION NOT NULL CHECK (raw_product BETWEEN 0 AND 1),
    note            TEXT NOT NULL CHECK (length(trim(note)) > 0),
    set_by          BIGINT REFERENCES app_user(id) ON DELETE SET NULL,
    set_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS national_override_uniq
    ON national_override (ds_division_id, sector_id, COALESCE(subsector_id, 0),
                          hazard_type_id, year_start, year_end);

COMMENT ON TABLE national_override IS
    'Administrator H x E for one division on the national map only (Expert and '
    'Final bases); provincial results never read it (NOTED-22/23 item 4).';

COMMIT;
