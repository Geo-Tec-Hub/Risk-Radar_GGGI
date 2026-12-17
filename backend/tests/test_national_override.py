"""An administrator's national H x E (client NOTED-22/23 item 4, Dec 2026).

The override replaces one division's product in the national computation only:
the national row uses it (and records it), the provincial row is untouched, and
the Official national map is not affected. Needs a database with the addendum
applied and a scope whose Final national map can compute. Rolled back.
"""

from __future__ import annotations

import json
import os

import asyncpg
import pytest

from app.engine.national import NationalRefusal, compute_national, national_scopes

DSN = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL is not set")
PERIOD = (2021, 2025)


class _Rollback(Exception):
    pass


@pytest.mark.asyncio
async def test_override_changes_the_national_row_only():
    conn = await asyncpg.connect(DSN)
    try:
        if not await conn.fetchval("SELECT to_regclass('national_override') IS NOT NULL"):
            pytest.skip("schema_national_override_addendum.sql not applied")
        with pytest.raises(_Rollback):
            async with conn.transaction():
                sc = None
                for cand in await national_scopes(conn):
                    if not isinstance(await compute_national(conn, cand, *PERIOD, "final"),
                                      NationalRefusal):
                        sc = cand
                        break
                if sc is None:
                    pytest.skip("no scope can compute a Final national map here")
                row = await conn.fetchrow(
                    """SELECT vr.ds_division_id, vr.profile_id FROM vulnerability_result vr
                         JOIN vulnerability_profile vp ON vp.id = vr.profile_id
                        WHERE vr.index_scope = 'national' AND vr.source = 'final'
                          AND vp.sector_id = $1 AND vp.subsector_id IS NOT DISTINCT FROM $2
                          AND vp.hazard_type_id = $3 AND vr.year_start = $4
                        ORDER BY vr.ds_division_id LIMIT 1""",
                    sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"], PERIOD[0])
                d, pid = row["ds_division_id"], row["profile_id"]

                async def provincial():
                    return await conn.fetchval(
                        """SELECT vulnerability_index FROM vulnerability_result
                            WHERE ds_division_id = $1 AND profile_id = $2
                              AND index_scope = 'provincial' AND source = 'data'
                              AND year_start = $3""", d, pid, PERIOD[0])

                before = await provincial()
                await conn.execute(
                    """INSERT INTO national_override (ds_division_id, sector_id, subsector_id,
                           hazard_type_id, year_start, year_end, raw_product, note)
                       VALUES ($1, $2, $3, $4, $5, $6, 0.99, 'matches earlier findings')""",
                    d, sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"], *PERIOD)
                await compute_national(conn, sc, *PERIOD, "final")
                await compute_national(conn, sc, *PERIOD, "data")
                nat = await conn.fetchrow(
                    """SELECT vulnerability_index, method FROM vulnerability_result
                        WHERE ds_division_id = $1 AND profile_id = $2
                          AND index_scope = 'national' AND source = 'final'
                          AND year_start = $3""", d, pid, PERIOD[0])
                m = json.loads(nat["method"]) if isinstance(nat["method"], str) else nat["method"]
                assert m["national_override"]["value"] == pytest.approx(0.99)
                assert nat["vulnerability_index"] == pytest.approx(1.0)  # new national max
                official = await conn.fetchval(
                    """SELECT method FROM vulnerability_result
                        WHERE ds_division_id = $1 AND profile_id = $2
                          AND index_scope = 'national' AND source = 'data'
                          AND year_start = $3""", d, pid, PERIOD[0])
                assert official is None or "national_override" not in official
                assert await provincial() == before
                raise _Rollback
    finally:
        await conn.close()
