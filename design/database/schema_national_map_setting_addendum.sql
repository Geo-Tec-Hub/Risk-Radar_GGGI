-- schema_national_map_setting_addendum.sql
-- Added 2026-12-17 (client NOTED-22/23 items 3 and 7, owner decisions).
--
-- TWO ADMINISTRATOR SETTINGS FOR THE NATIONAL MAP, in one table.
--
--   hidden          The national map of a sector (or one subsector, or one
--                   hazard of it) is withheld for now. Inland Fishery and
--                   Vegetable & Other Field Crops exist in Central only, and
--                   Tourism has no meaningful data in most provinces, so a
--                   "national" map of them misleads. It is a switch, not a
--                   deletion: the national index is still computed and the
--                   map comes back when the row is removed. province_id NULL.
--
--   not_assessed    A province deliberately not assessed for this scope
--   not_applicable  (Western: Irrigation) or where it does not apply
--                   (Northern, Eastern, North Central: Landslide for Human
--                   Settlements, Potable Water and Transport). Those provinces
--                   have no profile, so the national map used to draw them as
--                   plain grey with no explanation; it now labels them.
--                   province_id required.
--
-- subsector_id NULL = the whole sector; hazard_type_id NULL = every hazard.

BEGIN;

CREATE TABLE IF NOT EXISTS national_map_setting (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    setting         TEXT NOT NULL
                    CHECK (setting IN ('hidden', 'not_assessed', 'not_applicable')),
    sector_id       BIGINT NOT NULL REFERENCES sector(id) ON DELETE CASCADE,
    subsector_id    BIGINT REFERENCES subsector(id) ON DELETE CASCADE,
    hazard_type_id  BIGINT REFERENCES hazard_type(id) ON DELETE CASCADE,
    province_id     BIGINT REFERENCES province(id) ON DELETE CASCADE,
    note            TEXT,
    set_by          BIGINT REFERENCES app_user(id) ON DELETE SET NULL,
    set_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT national_map_setting_province_ck CHECK (
        (setting = 'hidden') = (province_id IS NULL))
);

CREATE UNIQUE INDEX IF NOT EXISTS national_map_setting_uniq
    ON national_map_setting (sector_id, COALESCE(subsector_id, 0),
                             COALESCE(hazard_type_id, 0), COALESCE(province_id, 0));

COMMENT ON TABLE national_map_setting IS
    'Administrator settings for the national map: hide a scope for now, or '
    'label a province as not assessed / not applicable (NOTED-22/23 items 3, 7).';

-- The owner's initial settings (NOTED-23). ON CONFLICT: safe to re-run.
INSERT INTO national_map_setting (setting, sector_id, subsector_id, note)
SELECT 'hidden', s.id, ss.id, v.note
  FROM (VALUES ('INLAND_FISHERY', NULL::text, 'Central Province only'),
               ('AGRICULTURE', 'VEGETABLE_OTHER_FIELD_CROPS', 'Central Province only'),
               ('TOURISM', NULL, 'Not enough data in each province yet')) AS v(sec, sub, note)
  JOIN sector s ON s.code = v.sec
  LEFT JOIN subsector ss ON ss.code = v.sub AND ss.sector_id = s.id
 WHERE v.sub IS NULL OR ss.id IS NOT NULL
ON CONFLICT DO NOTHING;

INSERT INTO national_map_setting (setting, sector_id, subsector_id, hazard_type_id,
                                  province_id, note)
SELECT v.setting, s.id, ss.id, h.id, p.id, v.note
  FROM (VALUES
          ('not_assessed',   'WATER', 'IRRIGATION_WATER', NULL::text, 'WES', 'Not assessed'),
          ('not_applicable', 'HUMAN_SETTLEMENTS', NULL, 'landslide', 'NOR', 'Not applicable'),
          ('not_applicable', 'HUMAN_SETTLEMENTS', NULL, 'landslide', 'EAS', 'Not applicable'),
          ('not_applicable', 'HUMAN_SETTLEMENTS', NULL, 'landslide', 'NCE', 'Not applicable'),
          ('not_applicable', 'WATER', 'POTABLE_WATER', 'landslide', 'NOR', 'Not applicable'),
          ('not_applicable', 'WATER', 'POTABLE_WATER', 'landslide', 'EAS', 'Not applicable'),
          ('not_applicable', 'WATER', 'POTABLE_WATER', 'landslide', 'NCE', 'Not applicable'),
          ('not_applicable', 'TRANSPORTATION', NULL, 'landslide', 'NOR', 'Not applicable'),
          ('not_applicable', 'TRANSPORTATION', NULL, 'landslide', 'EAS', 'Not applicable'),
          ('not_applicable', 'TRANSPORTATION', NULL, 'landslide', 'NCE', 'Not applicable')
       ) AS v(setting, sec, sub, hz, prov, note)
  JOIN sector s ON s.code = v.sec
  LEFT JOIN subsector ss ON ss.code = v.sub AND ss.sector_id = s.id
  LEFT JOIN hazard_type h ON h.code = v.hz
  JOIN province p ON p.code = v.prov
 WHERE (v.sub IS NULL OR ss.id IS NOT NULL) AND (v.hz IS NULL OR h.id IS NOT NULL)
ON CONFLICT DO NOTHING;

COMMIT;
