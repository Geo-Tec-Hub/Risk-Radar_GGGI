"""Experts' national index values (client request, 31 Dec 2026).

Drives the endpoint functions against a real database: averaging, the approval
step, undo, the administrator's precedence, and divisions with no provincial
score. Provincial results the scope lacks are filled in first. Rolled back.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import asyncpg
import pytest
from fastapi import HTTPException

from app.deps import load_user
from app.engine.national import compute_national, national_scopes
from app.routers.approvals import _apply
from app.routers.assessments import _OneConn
from app.routers.national_entries import (
    NationalEntryIn, NationalEntryUndo, enter, info, undo, withdraw)
from app.routers.national_overrides import (
    NationalOverrideIn, NationalOverrideKey, remove_override, set_override)

DSN = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL is not set")
PERIOD = "2021-2025"
ADMIN = SimpleNamespace(id=None)


class _Rollback(Exception):
    pass


class Case:
    """One scope, two divisions of one province (`bare` has no provincial score
    on any track), two experts of that province and one of another."""

    async def prepare(self, conn):
        self.conn, self.pool = conn, _OneConn(conn)
        self.sc = sc = (await national_scopes(conn))[0]
        scope = (sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"])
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
            *scope)
        divs = await conn.fetch(
            """SELECT d.id, d.code, d.province_id FROM ds_division d
                 JOIN vulnerability_profile vp ON vp.province_id = d.province_id
                WHERE vp.is_active AND vp.sector_id = $1 AND vp.subsector_id IS NOT DISTINCT FROM $2
                  AND vp.hazard_type_id = $3 ORDER BY d.province_id, d.id LIMIT 2""", *scope)
        self.bare = divs[1]["code"]
        for table in ("national_override", "national_expert_entry"):
            await conn.execute("DELETE FROM %s WHERE ds_division_id = ANY($1::bigint[])" % table,
                               [d["id"] for d in divs])
        await conn.execute("DELETE FROM vulnerability_result WHERE ds_division_id = $1",
                           divs[1]["id"])
        self.key = dict(sector=sc["sector"], subsector=sc["subsector"], hazard=sc["hazard"],
                        period=PERIOD, dsCode=divs[0]["code"])
        other = await conn.fetchval("SELECT id FROM province WHERE id <> $1 LIMIT 1",
                                    divs[0]["province_id"])
        self.a = await self.user("a", divs[0]["province_id"])
        self.b = await self.user("b", divs[0]["province_id"])
        self.outsider = await self.user("c", other)

    async def user(self, tag, province_id):
        uid = await self.conn.fetchval(
            """INSERT INTO app_user (email, password_hash, full_name, province_id)
               VALUES ($1, 'x', $2, $3) RETURNING id""",
            "national-%s@example.test" % tag, "Expert %s" % tag.upper(), province_id)
        await self.conn.execute(
            """UPDATE app_user SET status = 'active', is_active = true, approved_by = id,
                      approved_at = now() WHERE id = $1""", uid)
        await self.conn.execute(
            "INSERT INTO user_role (user_id, role_id) SELECT $1, id FROM role WHERE code = 'expert'",
            uid)
        return await load_user(self.conn, uid)

    async def info(self, user=None, **over):
        return await info(**{**self.key, **over}, pool=self.pool, user=user)

    async def send(self, user, value, note="earlier findings", **over):
        return await enter(NationalEntryIn(**{**self.key, **over}, value=value, note=note),
                           self.pool, user)

    async def approve(self, user):
        """Apply the user's waiting request, the way the Approvals page does."""
        c = await self.conn.fetchrow(
            """SELECT * FROM pending_change WHERE submitted_by = $1 AND status = 'pending'
                ORDER BY id DESC LIMIT 1""", user.id)
        await _apply(self.pool, c, await load_user(self.conn, user.id))
        await self.conn.execute("UPDATE pending_change SET status = 'approved' WHERE id = $1",
                                c["id"])
        return c

    async def row(self, basis="expert", **over):
        r = await self.conn.fetchrow(
            """SELECT vr.hazard_index, vr.vulnerability_index, vr.method
                 FROM vulnerability_result vr JOIN ds_division d ON d.id = vr.ds_division_id
                WHERE d.code = $1 AND vr.sector_id = $2 AND vr.subsector_id IS NOT DISTINCT FROM $3
                  AND vr.hazard_type_id = $4 AND vr.source = $5::source_type
                  AND vr.index_scope = 'national' AND vr.year_start = 2021""",
            {**self.key, **over}["dsCode"], self.sc["sector_id"], self.sc["subsector_id"],
            self.sc["hazard_type_id"], basis)
        return r and {**dict(r), "method": json.loads(r["method"])}


async def _run(test):
    conn = await asyncpg.connect(DSN)
    try:
        if not await conn.fetchval("SELECT to_regclass('national_expert_entry') IS NOT NULL"):
            pytest.skip("schema_national_expert_entry_addendum.sql not applied")
        with pytest.raises(_Rollback):
            async with conn.transaction():
                case = Case()
                await case.prepare(conn)
                await test(case)
                raise _Rollback
    finally:
        await conn.close()


@pytest.mark.asyncio
async def test_a_value_counts_once_approved_and_experts_are_averaged():
    async def t(c):
        r = await c.send(c.a, 0.2)
        assert r.pending
        i = await c.info(c.a)
        assert i.experts == 0 and i.waiting.value == 0.2       # nothing published yet
        change = await c.approve(c.a)
        preview = json.loads(change["payload"])["preview"]
        assert preview["after"]["raw"] == pytest.approx(0.2)
        await c.send(c.b, 0.6)
        await c.approve(c.b)
        i = await c.info(c.a)
        assert (i.experts, i.mean) == (2, pytest.approx(0.4))
        assert [e.name for e in i.entries] == ["Expert A", "Expert B"]
        for basis in ("expert", "final"):
            m = (await c.row(basis))["method"]["national_experts"]
            assert m["value"] == pytest.approx(0.4) and m["count"] == 2
        # A person's new value replaces their old one; it is not a third vote.
        await c.send(c.a, 0.4)
        await c.approve(c.a)
        assert (await c.info()).mean == pytest.approx(0.5)
        # The Official national map never reads them.
        await compute_national(c.conn, c.sc, 2021, 2025, "data")
        official = await c.row("data")
        assert official is None or "national_experts" not in official["method"]
    await _run(t)


@pytest.mark.asyncio
async def test_names_are_only_for_experts_and_administrators():
    async def t(c):
        await c.send(c.a, 0.2)
        await c.approve(c.a)
        public = await c.info()
        assert public.experts == 1 and public.entries is None and not public.canEnter
        assert (await c.info(c.outsider)).entries is not None
    await _run(t)


@pytest.mark.asyncio
async def test_an_expert_of_another_province_may_not_enter():
    async def t(c):
        assert not (await c.info(c.outsider)).canEnter
        with pytest.raises(HTTPException) as no:
            await c.send(c.outsider, 0.2)
        assert no.value.status_code == 403
        assert await c.conn.fetchval("SELECT count(*) FROM national_expert_entry"
                                     " WHERE user_id = $1", c.outsider.id) == 0
    await _run(t)


@pytest.mark.asyncio
async def test_undo_steps_back_and_a_waiting_request_can_be_withdrawn():
    async def t(c):
        for v in (0.2, 0.9):
            await c.send(c.a, v)
            await c.approve(c.a)
        mine = (await c.info(c.a)).mine
        assert (mine.value, mine.previousValue) == (0.9, 0.2)

        await undo(NationalEntryUndo(**c.key, entryId=mine.id), c.pool, c.a)
        assert (await c.info(c.a)).mean == 0.9                 # undo waits for approval too
        await c.approve(c.a)
        i = await c.info(c.a)
        assert i.mean == 0.2 and i.mine.previousValue is None
        with pytest.raises(HTTPException) as stale:
            await undo(NationalEntryUndo(**c.key, entryId=mine.id), c.pool, c.a)
        assert stale.value.status_code == 409

        await undo(NationalEntryUndo(**c.key, entryId=i.mine.id), c.pool, c.a)
        await c.approve(c.a)
        assert (await c.info(c.a)).experts == 0                # calculated value again
        assert "national_experts" not in ((await c.row("final"))["method"])

        # A newer request replaces the one waiting; withdrawing leaves none.
        await c.send(c.a, 0.3)
        await c.send(c.a, 0.4)
        n = """SELECT count(*) FROM pending_change WHERE submitted_by = $1 AND status = 'pending'"""
        assert await c.conn.fetchval(n, c.a.id) == 1
        await withdraw(NationalOverrideKey(**c.key), c.pool, c.a)
        assert await c.conn.fetchval(n, c.a.id) == 0
        assert (await c.info(c.a)).experts == 0
    await _run(t)


@pytest.mark.asyncio
async def test_the_administrators_value_wins_until_removed():
    async def t(c):
        await c.send(c.a, 0.2)
        await c.approve(c.a)
        await set_override(NationalOverrideIn(**c.key, value=1.0, note="agreed value"),
                           c.pool, ADMIN)
        r = await c.row("final")
        assert r["method"]["national_override"]["value"] == 1.0
        assert r["vulnerability_index"] == pytest.approx(1.0)
        await remove_override(NationalOverrideKey(**c.key), c.pool, ADMIN)
        r = await c.row("final")
        assert "national_override" not in r["method"]
        assert r["method"]["national_experts"]["value"] == 0.2
    await _run(t)


@pytest.mark.asyncio
async def test_a_division_without_a_provincial_score_joins_the_map():
    async def t(c):
        await compute_national(c.conn, c.sc, 2021, 2025, "final")
        assert await c.row("final", dsCode=c.bare) is None
        await c.send(c.a, 0.3, dsCode=c.bare)
        await c.approve(c.a)
        r = await c.row("final", dsCode=c.bare)
        assert r["hazard_index"] is None                       # nobody gave an H
        assert r["method"]["national_experts"] == {"value": 0.3, "count": 1, "calculated": None}
    await _run(t)
