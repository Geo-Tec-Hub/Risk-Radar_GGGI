"""An index save keeps figures other maps use (client NOTED-26, Dec 2026).

Irrigation Drought and Irrigation Flood share exposure variables. Saving Flood
"By Index" used to delete all of the expert's Flood figures, shared ones
included, which left their Drought set incomplete and the division unassessed
at the next recompute. Only variables no other active profile of the province
uses may be cleared.
Requires a database with the Central profiles and one account. Rolled back.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import asyncpg
import pytest

from app.engine.track import parameter_sets
from app.routers.assessments import (AssessmentIn, _members_shared, _OneConn, _profile,
                                     apply_save)

DSN = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL is not set")
PERIOD = (2021, 2025)


class _Rollback(Exception):
    pass


async def _ids(conn, prof) -> set[int]:
    return {r["indicator_id"] for r in await conn.fetch(
        """SELECT indicator_id FROM profile_indicator
            WHERE profile_id = $1 AND consensus IN ('agreed', 'contested')""", prof["id"])}


@pytest.mark.asyncio
async def test_index_save_keeps_figures_shared_with_other_maps():
    conn = await asyncpg.connect(DSN)
    try:
        with pytest.raises(_Rollback):
            async with conn.transaction():
                drought = await _profile(conn, "CEN", "WATER", "IRRIGATION_WATER", "drought")
                flood = await _profile(conn, "CEN", "WATER", "IRRIGATION_WATER", "flood")
                uid = await conn.fetchval("SELECT id FROM app_user ORDER BY id LIMIT 1")
                div = await conn.fetchrow(
                    "SELECT id, code FROM ds_division WHERE province_id = $1 ORDER BY id LIMIT 1",
                    drought["province_id"])
                if uid is None or div is None:
                    pytest.skip("needs one account and the Central divisions")
                d_ids, f_ids = await _ids(conn, drought), await _ids(conn, flood)
                own = {m["indicator_id"] for m in await _members_shared(conn, flood)
                       if not m["shared"]} & f_ids
                assert d_ids & f_ids, "drought and flood are expected to share variables"

                for table in ("track_index_entry", "track_withdrawal", "assessment_history"):
                    await conn.execute("DELETE FROM %s WHERE ds_division_id = $1" % table, div["id"])
                await conn.execute(
                    "DELETE FROM indicator_value WHERE ds_division_id = $1 AND source = 'expert'",
                    div["id"])
                await conn.executemany(
                    """INSERT INTO indicator_value (indicator_id, ds_division_id, source, user_id,
                           year_start, year_end, raw_value, derivation)
                       VALUES ($1, $2, 'expert', $3, $4, $5, 1.0, 'manual')""",
                    [(i, div["id"], uid, *PERIOD) for i in d_ids | f_ids])

                user = SimpleNamespace(id=uid, email="t@example.org", full_name="T",
                                       status="active", province=None, provinces=[],
                                       has_role=lambda r: r == "admin",
                                       is_province_admin=lambda p: False)
                r = await apply_save(_OneConn(conn), AssessmentIn(
                    province="CEN", sector="WATER", subsector="IRRIGATION_WATER",
                    hazard="flood", period="%d-%d" % PERIOD, track="expert",
                    dsCode=div["code"], mode="index", hazardIndex=0.4, exposureIndex=0.5), user)
                # The index entry alone scores Flood; kept figures are not averaged in.
                assert r.ok and r.entry == "index" and r.contributors == 1
                assert r.exposureIndex == pytest.approx(0.5)

                sets, _ = await parameter_sets(conn, drought, div["id"], "expert", *PERIOD,
                                               list(d_ids))
                assert set(sets) == {uid}, "the Drought set must still be complete"
                left = {x["indicator_id"] for x in await conn.fetch(
                    """SELECT indicator_id FROM indicator_value
                        WHERE ds_division_id = $1 AND source = 'expert'""", div["id"])}
                assert not left & own, "Flood-only figures are cleared"
                raise _Rollback
    finally:
        await conn.close()
