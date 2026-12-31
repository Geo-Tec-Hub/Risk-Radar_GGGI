"""Undo for the national H x E (client request, 31 Dec 2026).

Drives the endpoint functions themselves against a real database: two saves and
a removal, undone one at a time back to the calculated value. Provincial results
the scope lacks are filled in first, so it also runs on a freshly seeded
database. Rolled back.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from types import SimpleNamespace

import asyncpg
import pytest
from fastapi import HTTPException

from app.engine.national import national_scopes
from app.routers.national_overrides import (
    NationalOverrideIn, NationalOverrideKey, NationalOverrideUndo,
    last_change, remove_override, set_override, undo_override)

DSN = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL is not set")
PERIOD = "2021-2025"
ADMIN = SimpleNamespace(id=None)


class _Rollback(Exception):
    pass


class _OneConnection:
    """A pool that always hands out the test's own connection."""

    def __init__(self, conn):
        self.conn = conn

    @asynccontextmanager
    async def acquire(self):
        yield self.conn


async def _setup(conn):
    """One scope that can compute, and one of its divisions."""
    sc = (await national_scopes(conn))[0]
    args = (sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"])
    await conn.execute(
        """INSERT INTO vulnerability_result (ds_division_id, profile_id, hazard_type_id,
               sector_id, subsector_id, source, year_start, year_end, exposure_index,
               hazard_index, vulnerability_index, method, index_scope, bound_min, bound_max)
           SELECT d.id, vp.id, vp.hazard_type_id, vp.sector_id, vp.subsector_id, 'data',
                  2021, 2025, 0.5, (d.id % 10) / 10.0, 0.5, '{}'::jsonb, 'provincial', 0, 1
             FROM vulnerability_profile vp JOIN ds_division d ON d.province_id = vp.province_id
            WHERE vp.is_active AND vp.sector_id = $1 AND vp.subsector_id IS NOT DISTINCT FROM $2
              AND vp.hazard_type_id = $3
              AND NOT EXISTS (SELECT 1 FROM vulnerability_result x
                               WHERE x.profile_id = vp.id AND x.source = 'data'
                                 AND x.index_scope = 'provincial' AND x.year_start = 2021)""",
        *args)
    code = await conn.fetchval(
        """SELECT d.code FROM vulnerability_result vr
             JOIN vulnerability_profile vp ON vp.id = vr.profile_id
             JOIN ds_division d ON d.id = vr.ds_division_id
            WHERE vp.sector_id = $1 AND vp.subsector_id IS NOT DISTINCT FROM $2
              AND vp.hazard_type_id = $3 AND vp.is_active AND vr.year_start = 2021
              AND vr.index_scope = 'provincial' AND vr.source = 'data'
              AND NOT EXISTS (SELECT 1 FROM national_override o
                               WHERE o.ds_division_id = d.id)
            ORDER BY d.code LIMIT 1""", *args)
    return dict(sector=sc["sector"], subsector=sc["subsector"], hazard=sc["hazard"],
                period=PERIOD, dsCode=code)


async def _on_map(conn, key):
    """The override the Final national map was last computed with, or None."""
    return await conn.fetchval(
        """SELECT (vr.method->'national_override'->>'value')::float8
             FROM vulnerability_result vr
             JOIN ds_division d ON d.id = vr.ds_division_id
             JOIN sector s ON s.id = vr.sector_id
             JOIN hazard_type h ON h.id = vr.hazard_type_id
             LEFT JOIN subsector ss ON ss.id = vr.subsector_id
            WHERE d.code = $1 AND s.code = $2 AND h.code = $3
              AND ss.code IS NOT DISTINCT FROM $4 AND vr.source = 'final'
              AND vr.index_scope = 'national' AND vr.year_start = 2021""",
        key["dsCode"], key["sector"], key["hazard"], key["subsector"])


@pytest.mark.asyncio
async def test_undo_steps_back_through_every_change():
    conn = await asyncpg.connect(DSN)
    try:
        if not await conn.fetchval("SELECT to_regclass('national_override_history') IS NOT NULL"):
            pytest.skip("schema_national_override_history_addendum.sql not applied")
        with pytest.raises(_Rollback):
            async with conn.transaction():
                key = await _setup(conn)
                pool = _OneConnection(conn)

                async def last():
                    return await last_change(**key, pool=pool, user=ADMIN)

                async def save(value, note):
                    await set_override(NationalOverrideIn(**key, value=value, note=note), pool, ADMIN)

                async def undo(change_id):
                    return await undo_override(
                        NationalOverrideUndo(**key, changeId=change_id), pool, ADMIN)

                assert await last() is None

                await save(0.4, "right value")
                first = await last()
                assert first.previousValue is None          # nothing was set before

                await save(0.9, "wrong value")
                await save(0.9, "wrong value")              # same again: not a change
                second = await last()
                assert (second.previousValue, second.previousNote) == (0.4, "right value")
                assert await _on_map(conn, key) == 0.9

                # The administrator is looking at an older change than the latest.
                with pytest.raises(HTTPException) as stale:
                    await undo(first.id)
                assert stale.value.status_code == 409
                assert await _on_map(conn, key) == 0.9

                await undo(second.id)
                assert await _on_map(conn, key) == 0.4
                assert (await last()).id == first.id

                # Removing by mistake is undone too, reason included.
                await remove_override(NationalOverrideKey(**key), pool, ADMIN)
                assert await _on_map(conn, key) is None
                await undo((await last()).id)
                assert await _on_map(conn, key) == 0.4
                assert await conn.fetchval(
                    """SELECT o.note FROM national_override o
                         JOIN ds_division d ON d.id = o.ds_division_id
                        WHERE d.code = $1""", key["dsCode"]) == "right value"

                await undo(first.id)                        # back to the calculated value
                assert await _on_map(conn, key) is None
                assert await last() is None
                with pytest.raises(HTTPException) as nothing:
                    await undo(first.id)
                assert nothing.value.status_code == 404
                raise _Rollback
    finally:
        await conn.close()
