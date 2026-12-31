-- Client NOTED-26 (Dec 2026): put back the shared expert figures that a
-- "By Index" save on Irrigation Flood deleted, so Central Irrigation Drought is
-- assessed again (Doluwa, Galewela, Hanguranketa, Kothmale West).
--
-- WHERE THE VALUES COME FROM. Every save first copies the division's figures to
-- assessment_history. For each expert who still holds part of the Irrigation
-- Drought set, the missing figures are taken from the newest such copy made
-- before one of that expert's own saves. Nothing is estimated and no existing
-- figure is changed.
--
-- WHAT IS SKIPPED. A division already scored on the expert track or withdrawn;
-- an expert with a Drought index entry; copies older than the last Remove of
-- Drought; and any expert whose set would STILL be incomplete.
--
-- One-off data fix, safe to re-run. Run it after the deploy of the fix:
--   sudo -u riskradar /srv/riskradar/app/server/deploy.sh sql server/sql/noted26_restore_irrigation_drought.sql
-- then Import -> Published scores -> Central -> "Recompute this province"
-- (2021-2025), then "Compute national index".
-- To see the figures only, without changing anything:
--   psql -d riskradar -v preview=1 -f server/sql/noted26_restore_irrigation_drought.sql

\set ON_ERROR_STOP on
BEGIN;

CREATE TEMP TABLE n26_restore ON COMMIT DROP AS
WITH prof AS (
    SELECT vp.* FROM vulnerability_profile vp
      JOIN province p     ON p.id = vp.province_id AND p.code = 'CEN'
      JOIN sector s       ON s.id = vp.sector_id AND s.code = 'WATER'
      JOIN subsector ss   ON ss.id = vp.subsector_id AND ss.code = 'IRRIGATION_WATER'
      JOIN hazard_type h  ON h.id = vp.hazard_type_id AND h.code = 'drought'
     WHERE vp.is_active
), need AS (
    SELECT pi.indicator_id FROM profile_indicator pi JOIN prof ON prof.id = pi.profile_id
     WHERE pi.consensus IN ('agreed', 'contested')
), div AS (
    SELECT d.id, d.code, d.name,
           (SELECT max(h.created_at) FROM assessment_history h
             WHERE h.ds_division_id = d.id AND h.sector_id = prof.sector_id
               AND h.subsector_id IS NOT DISTINCT FROM prof.subsector_id
               AND h.hazard_type_id = prof.hazard_type_id AND h.source = 'expert'
               AND h.year_start = 2021 AND h.year_end = 2025
               AND h.reason = 'before a removal') AS cutoff
      FROM ds_division d CROSS JOIN prof
     WHERE d.code IN ('KA3', 'MA3', 'NU2', 'NU4') AND d.province_id = prof.province_id
       AND NOT EXISTS (SELECT 1 FROM vulnerability_result r
                        WHERE r.ds_division_id = d.id AND r.profile_id = prof.id
                          AND r.source = 'expert' AND r.index_scope = 'provincial'
                          AND r.year_start = 2021 AND r.year_end = 2025)
       AND NOT EXISTS (SELECT 1 FROM track_withdrawal w
                        WHERE w.ds_division_id = d.id AND w.sector_id = prof.sector_id
                          AND w.subsector_id IS NOT DISTINCT FROM prof.subsector_id
                          AND w.hazard_type_id = prof.hazard_type_id AND w.source = 'expert'
                          AND w.year_start = 2021 AND w.year_end = 2025)
), held AS (
    SELECT iv.ds_division_id, iv.user_id, iv.indicator_id
      FROM indicator_value iv JOIN div ON div.id = iv.ds_division_id
      JOIN need USING (indicator_id)
     WHERE iv.source = 'expert' AND iv.scenario_id IS NULL AND iv.user_id IS NOT NULL
       AND iv.year_start = 2021 AND iv.year_end = 2025
       AND (div.cutoff IS NULL OR iv.updated_at > div.cutoff)
), person AS (
    SELECT DISTINCT held.ds_division_id, held.user_id FROM held CROSS JOIN prof
     WHERE NOT EXISTS (SELECT 1 FROM track_index_entry t
                        WHERE t.ds_division_id = held.ds_division_id AND t.user_id = held.user_id
                          AND t.sector_id = prof.sector_id
                          AND t.subsector_id IS NOT DISTINCT FROM prof.subsector_id
                          AND t.hazard_type_id = prof.hazard_type_id AND t.source = 'expert'
                          AND t.year_start <= 2021)
), missing AS (
    SELECT person.*, need.indicator_id FROM person CROSS JOIN need
     WHERE NOT EXISTS (SELECT 1 FROM held WHERE held.ds_division_id = person.ds_division_id
                          AND held.user_id = person.user_id
                          AND held.indicator_id = need.indicator_id)
), found AS (
    SELECT DISTINCT ON (m.ds_division_id, m.user_id, m.indicator_id)
           m.*, (f ->> 'raw_value')::float8 AS raw_value, f ->> 'derivation' AS derivation,
           f ->> 'data_source' AS data_source, f ->> 'notes' AS notes, h.created_at AS copied_at
      FROM missing m JOIN div ON div.id = m.ds_division_id
      JOIN assessment_history h ON h.ds_division_id = m.ds_division_id AND h.source = 'expert'
           AND h.year_start = 2021 AND h.year_end = 2025
           AND h.reason = 'before a save' AND h.created_by = m.user_id
           AND (div.cutoff IS NULL OR h.created_at > div.cutoff)
      CROSS JOIN LATERAL jsonb_array_elements(h.snapshot -> 'figures') f
     WHERE (f ->> 'user_id')::bigint = m.user_id
       AND (f ->> 'indicator_id')::bigint = m.indicator_id
     ORDER BY m.ds_division_id, m.user_id, m.indicator_id, h.id DESC
)
SELECT found.* FROM found
 WHERE NOT EXISTS (SELECT 1 FROM missing m
                    WHERE m.ds_division_id = found.ds_division_id AND m.user_id = found.user_id
                      AND NOT EXISTS (SELECT 1 FROM found f2
                                       WHERE f2.ds_division_id = m.ds_division_id
                                         AND f2.user_id = m.user_id
                                         AND f2.indicator_id = m.indicator_id));

\echo '== figures to restore (a division not listed here must be re-entered by the expert) =='
SELECT d.code, d.name, r.user_id, ic.code AS variable, r.raw_value, r.copied_at
  FROM n26_restore r JOIN ds_division d ON d.id = r.ds_division_id
  JOIN indicator_catalog ic ON ic.id = r.indicator_id
 ORDER BY d.code, r.user_id, ic.code;

\if :{?preview}
\echo 'preview only: nothing changed'
ROLLBACK;
\else
INSERT INTO indicator_value (indicator_id, ds_division_id, source, user_id, year_start,
                             year_end, raw_value, derivation, data_source, notes)
SELECT indicator_id, ds_division_id, 'expert', user_id, 2021, 2025, raw_value,
       derivation::derivation_type, data_source,
       concat_ws(' | ', notes, 'restored after an index save on another map (NOTED-26)')
  FROM n26_restore
ON CONFLICT DO NOTHING;
COMMIT;
\endif
