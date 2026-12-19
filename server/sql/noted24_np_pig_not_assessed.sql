-- Client NOTED-24 item 4 (19 Dec 2026): Northern Province did not assess
-- Pig & Sheep farming for drought or flood. Show NP as "Not assessed" on
-- those national maps instead of leaving it blank.
--
-- One-off data change, safe to re-run (ON CONFLICT DO NOTHING). The same
-- rows can be added or removed by hand under Admin -> National maps.
--   sudo -u riskradar /srv/riskradar/app/server/deploy.sh sql server/sql/noted24_np_pig_not_assessed.sql
BEGIN;

INSERT INTO national_map_setting (setting, sector_id, subsector_id, hazard_type_id,
                                  province_id, note)
SELECT 'not_assessed', s.id, ss.id, h.id, p.id, 'Not assessed'
  FROM sector s
  JOIN subsector ss ON ss.sector_id = s.id AND ss.code = 'PIG_AND_SHEEP_FARMING'
  JOIN hazard_type h ON h.code IN ('drought', 'flood')
  JOIN province p ON p.code = 'NOR'
 WHERE s.code = 'LIVESTOCK'
ON CONFLICT DO NOTHING;

SELECT count(*) AS np_pig_rows FROM national_map_setting nms
  JOIN province p ON p.id = nms.province_id
  JOIN subsector ss ON ss.id = nms.subsector_id
 WHERE p.code = 'NOR' AND ss.code = 'PIG_AND_SHEEP_FARMING';

COMMIT;
