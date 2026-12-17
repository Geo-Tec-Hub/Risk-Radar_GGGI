-- Remove everything stamped 2026-2030 (client NOTED-22/23 item 8, Dec 2026).
--
-- WHY. A recompute run for 2026-2030 carried the 2021-2025 figures forward and
-- published them as 2026-2030 maps for Central and Uva. The owner asked to
-- remove those maps AND any data entered for 2026-2030. The engine now refuses
-- to map a period with no figures entered for it (engine/vulnerability.py,
-- variables_without_period_values), so this does not come back.
--
-- WHAT. Every row stamped year_start = 2026 AND year_end = 2030 in:
--   vulnerability_result (provincial and national, every track)
--   indicator_value      (official, expert and community figures)
--   track_index_entry    (expert / community index entries)
--   track_withdrawal, assessment_history (bookkeeping for those entries)
-- Waiting approvals for 2026-2030 are rejected with a note, not deleted.
--
-- HOW TO RUN (on the server, after the deploy that brings this file):
--   server/deploy.sh sql server/sql/cleanup_period_2026_2030.sql
-- deploy.sh takes a full database backup first. The rows are also copied to
-- schema backup_2026_2030 (kept across runs), all in one transaction.
-- To see the counts only, without changing anything:
--   psql -d riskradar -v preview=1 -f server/sql/cleanup_period_2026_2030.sql
--
-- It lives in server/sql/, not backend/db/, on purpose: it is a one-off data
-- fix, not a schema change, so it must not stop the automatic deploy.
--
-- Afterwards 2026-2030 disappears from the map's Period list by itself
-- (GET /api/vulnerability/periods lists only periods that hold results).

\set ON_ERROR_STOP on
\if :{?preview}
  \set apply 0
\else
  \set apply 1
\endif

\echo '== rows stamped 2026-2030 =='
SELECT 'vulnerability_result' AS tbl, source::text, index_scope::text AS scope,
       p.name AS province, count(*)
  FROM vulnerability_result vr
  JOIN ds_division d ON d.id = vr.ds_division_id
  JOIN province p ON p.id = d.province_id
 WHERE vr.year_start = 2026 AND vr.year_end = 2030
 GROUP BY 1, 2, 3, 4
UNION ALL
SELECT 'indicator_value', source::text, NULL, p.name, count(*)
  FROM indicator_value iv
  JOIN ds_division d ON d.id = iv.ds_division_id
  JOIN province p ON p.id = d.province_id
 WHERE iv.year_start = 2026 AND iv.year_end = 2030
 GROUP BY 1, 2, 3, 4
UNION ALL
SELECT 'track_index_entry', source::text, NULL, p.name, count(*)
  FROM track_index_entry t
  JOIN ds_division d ON d.id = t.ds_division_id
  JOIN province p ON p.id = d.province_id
 WHERE t.year_start = 2026 AND t.year_end = 2030
 GROUP BY 1, 2, 3, 4
ORDER BY 1, 2, 3, 4;

\if :apply
BEGIN;

-- Backups ACCUMULATE: a second run never overwrites the first one's copy.
CREATE SCHEMA IF NOT EXISTS backup_2026_2030;
CREATE TABLE IF NOT EXISTS backup_2026_2030.vulnerability_result AS SELECT * FROM vulnerability_result WITH NO DATA;
INSERT INTO backup_2026_2030.vulnerability_result
    SELECT * FROM vulnerability_result WHERE year_start = 2026 AND year_end = 2030;
CREATE TABLE IF NOT EXISTS backup_2026_2030.indicator_value AS SELECT * FROM indicator_value WITH NO DATA;
INSERT INTO backup_2026_2030.indicator_value
    SELECT * FROM indicator_value WHERE year_start = 2026 AND year_end = 2030;
CREATE TABLE IF NOT EXISTS backup_2026_2030.track_index_entry AS SELECT * FROM track_index_entry WITH NO DATA;
INSERT INTO backup_2026_2030.track_index_entry
    SELECT * FROM track_index_entry WHERE year_start = 2026 AND year_end = 2030;
CREATE TABLE IF NOT EXISTS backup_2026_2030.track_withdrawal AS SELECT * FROM track_withdrawal WITH NO DATA;
INSERT INTO backup_2026_2030.track_withdrawal
    SELECT * FROM track_withdrawal WHERE year_start = 2026 AND year_end = 2030;
CREATE TABLE IF NOT EXISTS backup_2026_2030.assessment_history AS SELECT * FROM assessment_history WITH NO DATA;
INSERT INTO backup_2026_2030.assessment_history
    SELECT * FROM assessment_history WHERE year_start = 2026 AND year_end = 2030;

DELETE FROM vulnerability_result WHERE year_start = 2026 AND year_end = 2030;
-- computation_result.indicator_value_id is ON DELETE SET NULL: the toolbox
-- result stays, only its link to the deleted figure goes.
DELETE FROM indicator_value      WHERE year_start = 2026 AND year_end = 2030;
DELETE FROM track_index_entry    WHERE year_start = 2026 AND year_end = 2030;
DELETE FROM track_withdrawal     WHERE year_start = 2026 AND year_end = 2030;
DELETE FROM assessment_history   WHERE year_start = 2026 AND year_end = 2030;

UPDATE pending_change
   SET status = 'rejected', decided_at = now(),
       decision_note = '2026-2030 data removed (NOTED-22/23 item 8)'
 WHERE status = 'pending' AND payload->>'period' = '2026-2030';

COMMIT;
\echo '== removed; backups are in schema backup_2026_2030 =='
\else
\echo '== preview only: nothing changed. Run without -v preview=1 to remove. =='
\endif
