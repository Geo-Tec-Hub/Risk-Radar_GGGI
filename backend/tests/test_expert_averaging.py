"""Expert averaging: one assessment per person (client NOTED-22/23, Dec 2026).

A person counts once: by their index entry, or by a COMPLETE set of figures
for the profile entered after the scope was last Removed. Index and parameter
contributors are averaged together. Partial sets (shared variables entered
for another profile) and figures that survived a Remove are not counted.
Requires a database with Central Paddy Flood loaded and two accounts.
Rolled back.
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


async def _setup(conn):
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
    users = [r["id"] for r in await conn.fetch("SELECT id FROM app_user ORDER BY id LIMIT 2")]
    if prof is None or len(users) < 2:
        pytest.skip("needs Central Paddy Flood and two accounts")
    div = await conn.fetchval(
        """SELECT ds_division_id FROM vulnerability_result
            WHERE profile_id = $1 AND source = 'data' AND year_start = $2
            ORDER BY ds_division_id LIMIT 1""", prof["id"], PERIOD[0])
    return prof, users, div


async def _copy_official(conn, prof, div, user, factor=1.0, domain=None):
    """Give `user` expert figures = official x factor (only one domain if given)."""
    await conn.execute(
        """INSERT INTO indicator_value (indicator_id, ds_division_id, source,
               user_id, year_start, year_end, raw_value, derivation)
           SELECT DISTINCT ON (iv.indicator_id) iv.indicator_id, iv.ds_division_id,
                  'expert', $3, $4, $5, iv.raw_value * $6, 'manual'
             FROM indicator_value iv
             JOIN profile_indicator pi ON pi.indicator_id = iv.indicator_id
                                      AND pi.profile_id = $1
                                      AND pi.consensus IN ('agreed', 'contested')
            WHERE iv.ds_division_id = $2 AND iv.source = 'data'
              AND ($7::text IS NULL OR pi.domain::text = $7)
            ORDER BY iv.indicator_id, iv.year_start DESC, iv.id DESC""",
        prof["id"], div, user, *PERIOD, factor, domain)


async def _index(conn, prof, div, user, h, e):
    await conn.execute(
        """INSERT INTO track_index_entry (ds_division_id, sector_id, subsector_id,
               hazard_type_id, source, user_id, year_start, year_end,
               hazard_index, exposure_index)
           VALUES ($1, $2, $3, $4, 'expert', $5, $6, $7, $8, $9)""",
        div, prof["sector_id"], prof["subsector_id"], prof["hazard_type_id"],
        user, *PERIOD, h, e)


async def _run(test):
    conn = await asyncpg.connect(DSN)
    try:
        with pytest.raises(_Rollback):
            async with conn.transaction():
                await test(conn, *(await _setup(conn)))
                raise _Rollback
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_parameter_and_index_experts_are_averaged():
    async def t(conn, prof, users, div):
        a, b = users
        await _copy_official(conn, prof, div, a)
        alone = await compute_track_division(conn, prof["id"], div, "expert", *PERIOD)
        assert alone["ok"] and alone["entry"] == "parameters" and alone["contributors"] == 1
        await _index(conn, prof, div, b, 0.3125, 0.5)
        r = await compute_track_division(conn, prof["id"], div, "expert", *PERIOD)
        assert r["entry"] == "mixed" and r["contributors"] == 2
        assert r["hazardIndex"] == pytest.approx((alone["hazardIndex"] + 0.3125) / 2)
        assert r["exposureIndex"] == pytest.approx((alone["exposureIndex"] + 0.5) / 2)
    await _run(t)


@pytest.mark.asyncio
async def test_a_partial_set_is_not_averaged_in():
    async def t(conn, prof, users, div):
        a, b = users
        await _copy_official(conn, prof, div, a, domain="hazard")   # shared variables only
        await _index(conn, prof, div, b, 0.3125, 0.5)
        r = await compute_track_division(conn, prof["id"], div, "expert", *PERIOD)
        assert r["entry"] == "index" and r["contributors"] == 1
        assert r["exposureIndex"] == pytest.approx(0.5)
    await _run(t)


@pytest.mark.asyncio
async def test_figures_left_by_a_remove_are_not_counted():
    async def t(conn, prof, users, div):
        a, b = users
        await _copy_official(conn, prof, div, a)
        # The scope was Removed on this division after those figures were entered.
        await conn.execute(
            """INSERT INTO assessment_history (ds_division_id, sector_id, subsector_id,
                   hazard_type_id, source, year_start, year_end, snapshot, reason, created_by)
               VALUES ($1, $2, $3, $4, 'expert', $5, $6, '{}'::jsonb, 'before a removal', $7)""",
            div, prof["sector_id"], prof["subsector_id"], prof["hazard_type_id"], *PERIOD, a)
        await _index(conn, prof, div, b, 0.3125, 0.5)
        r = await compute_track_division(conn, prof["id"], div, "expert", *PERIOD)
        assert r["entry"] == "index" and r["contributors"] == 1
        assert r["hazardIndex"] == pytest.approx(0.3125)
    await _run(t)


@pytest.mark.asyncio
async def test_two_parameter_experts_average_their_own_scores():
    async def t(conn, prof, users, div):
        a, b = users
        await _copy_official(conn, prof, div, a)
        ra = await compute_track_division(conn, prof["id"], div, "expert", *PERIOD)
        await conn.execute("DELETE FROM indicator_value WHERE user_id = $1 AND source = 'expert'"
                           " AND ds_division_id = $2", a, div)
        await _copy_official(conn, prof, div, b, factor=0.5)
        rb = await compute_track_division(conn, prof["id"], div, "expert", *PERIOD)
        await _copy_official(conn, prof, div, a)
        r = await compute_track_division(conn, prof["id"], div, "expert", *PERIOD)
        assert r["entry"] == "parameters" and r["contributors"] == 2
        # Each person is scored on their own figures and the two scores averaged
        # (the range is widened by both sets, so not exactly the mean of the
        # two separate runs, but always between them).
        lo, hi = sorted((ra["hazardIndex"], rb["hazardIndex"]))
        assert lo - 0.01 <= r["hazardIndex"] <= hi + 0.01
        assert ra["hazardIndex"] != pytest.approx(rb["hazardIndex"])
    await _run(t)
