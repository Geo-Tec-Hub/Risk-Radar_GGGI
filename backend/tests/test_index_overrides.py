"""An index entry overrides leftover parameter figures (client NOTED-22/23
items 2 and 5, Dec 2026).

The admin account's parameter figures for shared variables survived Remove,
came back when an expert re-assessed by index, and were averaged in: the
expert entered E = 0.50 and the summary showed 0.2503. With any index entry on
a division, the score now rests on the index entries alone, and the panel says
no raw data was entered. Requires a database with Central loaded. Rolled back.
"""

from __future__ import annotations

import os

import asyncpg
import pytest

from app.engine.track import compute_track_division

DSN = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL is not set")
SCOPE = ("Central", "Agriculture Sector", "Paddy", "Flood")
PERIOD = (2021, 2025)


class _Rollback(Exception):
    pass


@pytest.mark.asyncio
async def test_index_entry_is_not_averaged_with_leftover_figures():
    conn = await asyncpg.connect(DSN)
    try:
        with pytest.raises(_Rollback):
            async with conn.transaction():
                province, sector, subsector, hazard = SCOPE
                prof = await conn.fetchrow(
                    """SELECT vp.* FROM vulnerability_profile vp
                         JOIN province p ON p.id = vp.province_id
                         JOIN sector s ON s.id = vp.sector_id
                         JOIN subsector ss ON ss.id = vp.subsector_id
                         JOIN hazard_type h ON h.id = vp.hazard_type_id
                        WHERE vp.is_active AND p.name = $1 AND s.name = $2
                          AND ss.name = $3 AND h.name = $4""",
                    province, sector, subsector, hazard)
                users = [r["id"] for r in await conn.fetch(
                    "SELECT id FROM app_user ORDER BY id LIMIT 2")]
                if prof is None or len(users) < 2:
                    pytest.skip("needs Central Paddy Flood and two accounts")
                admin, expert = users
                div = await conn.fetchval(
                    """SELECT ds_division_id FROM vulnerability_result
                        WHERE profile_id = $1 AND source = 'data' AND year_start = $2
                        ORDER BY ds_division_id LIMIT 1""", prof["id"], PERIOD[0])
                # Leftover parameter figures from one account: the official ones.
                await conn.execute(
                    """INSERT INTO indicator_value (indicator_id, ds_division_id, source,
                           user_id, year_start, year_end, raw_value, derivation)
                       SELECT DISTINCT ON (iv.indicator_id) iv.indicator_id, iv.ds_division_id,
                              'expert', $3, $4, $5, iv.raw_value, 'manual'
                         FROM indicator_value iv
                         JOIN profile_indicator pi ON pi.indicator_id = iv.indicator_id
                                                  AND pi.profile_id = $1
                                                  AND pi.consensus IN ('agreed', 'contested')
                        WHERE iv.ds_division_id = $2 AND iv.source = 'data'
                        ORDER BY iv.indicator_id, iv.year_start DESC, iv.id DESC""",
                    prof["id"], div, admin, *PERIOD)
                r = await compute_track_division(conn, prof["id"], div, "expert", *PERIOD)
                assert r["ok"] and r["entry"] == "parameters", r

                # Another account then assesses the division by index.
                await conn.execute(
                    """INSERT INTO track_index_entry (ds_division_id, sector_id, subsector_id,
                           hazard_type_id, source, user_id, year_start, year_end,
                           hazard_index, exposure_index)
                       VALUES ($1, $2, $3, $4, 'expert', $5, $6, $7, 0.3125, 0.5)""",
                    div, prof["sector_id"], prof["subsector_id"], prof["hazard_type_id"],
                    expert, *PERIOD)
                r = await compute_track_division(conn, prof["id"], div, "expert", *PERIOD)
                assert r["ok"] and r["entry"] == "index", r
                assert r["contributors"] == 1
                assert r["hazardIndex"] == pytest.approx(0.3125)
                assert r["exposureIndex"] == pytest.approx(0.5)
                m = await conn.fetchval(
                    """SELECT method FROM vulnerability_result WHERE profile_id = $1
                          AND ds_division_id = $2 AND source = 'expert'
                          AND index_scope = 'provincial'""", prof["id"], div)
                assert '"overridden_parameter_contributors": 1' in m
                raise _Rollback
    finally:
        await conn.close()
