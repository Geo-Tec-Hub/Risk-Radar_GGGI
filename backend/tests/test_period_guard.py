"""No map for a period nobody has entered (client NOTED-22/23 item 8, Dec 2026).

A recompute for 2026-2030 carried every 2021-2025 figure forward and published
"2026-2030" maps for Central and Uva. The engine now refuses a period unless
every weighted variable has at least one official figure entered for it, and
the expert/community re-score only touches divisions with entries for it.

Requires a database with Central loaded (see test_engine_refusal). Everything
runs in a transaction that is rolled back.
"""

from __future__ import annotations

import os

import asyncpg
import pytest

from app.engine.track import recompute_track_province
from app.engine.vulnerability import Computation, Refusal, compute_profile

DSN = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL is not set")
SCOPE = ("Central", "Agriculture Sector", "Paddy", "Flood")


class _Rollback(Exception):
    pass


async def _profile(conn):
    province, sector, subsector, hazard = SCOPE
    prof = await conn.fetchrow(
        """SELECT vp.id, vp.province_id FROM vulnerability_profile vp
             JOIN province p ON p.id = vp.province_id
             JOIN sector s ON s.id = vp.sector_id
             LEFT JOIN subsector ss ON ss.id = vp.subsector_id
             JOIN hazard_type h ON h.id = vp.hazard_type_id
            WHERE vp.is_active AND p.name = $1 AND s.name = $2
              AND COALESCE(ss.name, '') = $3 AND h.name = $4""",
        province, sector, subsector, hazard)
    if prof is None:
        pytest.skip("no active %s profile - is Central loaded?" % (SCOPE,))
    ids = [r["indicator_id"] for r in await conn.fetch(
        """SELECT indicator_id FROM profile_indicator
            WHERE profile_id = $1 AND consensus IN ('agreed', 'contested')""", prof["id"])]
    return prof, ids


async def _no_values_for(conn, prof, ids, y0, y1):
    """Make sure the period really is empty for this profile in this province."""
    await conn.execute(
        """DELETE FROM indicator_value iv USING ds_division d
            WHERE d.id = iv.ds_division_id AND d.province_id = $1
              AND iv.indicator_id = ANY($2::bigint[])
              AND iv.year_start = $3 AND iv.year_end = $4""",
        prof["province_id"], ids, y0, y1)


@pytest.mark.asyncio
async def test_an_empty_period_is_refused_not_carried_forward():
    conn = await asyncpg.connect(DSN)
    try:
        with pytest.raises(_Rollback):
            async with conn.transaction():
                prof, ids = await _profile(conn)
                await _no_values_for(conn, prof, ids, 2026, 2030)
                r = await compute_profile(conn, prof["id"], 2026, 2030)
                assert isinstance(r, Refusal), "an empty period was mapped"
                assert "2026-2030" in r.reason
                assert r.variables, "the refusal must name the variables"
                raise _Rollback
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_the_entered_period_still_computes():
    conn = await asyncpg.connect(DSN)
    try:
        prof, _ = await _profile(conn)
        r = await compute_profile(conn, prof["id"], 2021, 2025)
        assert isinstance(r, Computation), r
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_expert_entries_are_not_carried_into_an_empty_period():
    conn = await asyncpg.connect(DSN)
    try:
        with pytest.raises(_Rollback):
            async with conn.transaction():
                prof, ids = await _profile(conn)
                div = await conn.fetchval(
                    "SELECT id FROM ds_division WHERE province_id = $1 ORDER BY id LIMIT 1",
                    prof["province_id"])
                user = await conn.fetchval("SELECT id FROM app_user ORDER BY id LIMIT 1")
                if user is None:
                    pytest.skip("no app_user to own an expert figure")
                for iid in ids:   # an expert figure for 2021-2025 only
                    await conn.execute(
                        """INSERT INTO indicator_value (indicator_id, ds_division_id, source,
                               user_id, year_start, year_end, raw_value, derivation)
                           VALUES ($1, $2, 'expert', $3, 2021, 2025, 1.0, 'manual')""",
                        iid, div, user)
                n = await recompute_track_province(conn, prof["id"], prof["province_id"],
                                                   2026, 2030)
                assert n == 0
                rows = await conn.fetchval(
                    """SELECT count(*) FROM vulnerability_result
                        WHERE profile_id = $1 AND source = 'expert'
                          AND year_start = 2026 AND year_end = 2030""", prof["id"])
                assert rows == 0
                raise _Rollback
    finally:
        await conn.close()
