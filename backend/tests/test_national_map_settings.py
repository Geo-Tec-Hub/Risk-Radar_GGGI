"""National map settings (client NOTED-22/23 items 3 and 7, Dec 2026).

`hidden` withholds a scope's national map (409, with the reason); a province
labelled not_assessed / not_applicable joins the national map with that state
and a note. Needs a database with the addendum applied and a national index
computed for Vegetable & OFC drought (Central only). Rolled back.
"""

from __future__ import annotations

import os

import asyncpg
import pytest
from fastapi import HTTPException

from app.routers.vulnerability import _national_results

DSN = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL is not set")
SCOPE = ("ALL", "AGRICULTURE", "VEGETABLE_OTHER_FIELD_CROPS", "drought", "2021-2025", 2021, 2025)


class _OnePool:
    """_national_results takes a pool; hand it one connection inside a transaction."""
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        class _Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, *exc):
                return False
        return _Ctx()


@pytest.mark.asyncio
async def test_hidden_scope_is_refused_and_labelled_provinces_are_drawn():
    conn = await asyncpg.connect(DSN)
    try:
        if not await conn.fetchval("SELECT to_regclass('national_map_setting') IS NOT NULL"):
            pytest.skip("schema_national_map_setting_addendum.sql not applied")
        tr = conn.transaction()
        await tr.start()
        try:
            await conn.execute("DELETE FROM national_map_setting")
            await conn.execute(
                """INSERT INTO national_map_setting (setting, sector_id, subsector_id, note)
                   SELECT 'hidden', s.id, ss.id, 'Central only' FROM sector s
                     JOIN subsector ss ON ss.sector_id = s.id
                    WHERE s.code = 'AGRICULTURE' AND ss.code = 'VEGETABLE_OTHER_FIELD_CROPS'""")
            with pytest.raises(HTTPException) as e:
                await _national_results(_OnePool(conn), *SCOPE, "data")
            assert e.value.status_code == 409 and "Central only" in e.value.detail

            await conn.execute("DELETE FROM national_map_setting")
            await conn.execute(
                """INSERT INTO national_map_setting (setting, sector_id, subsector_id, province_id)
                   SELECT 'not_applicable', s.id, ss.id, p.id FROM sector s
                     JOIN subsector ss ON ss.sector_id = s.id, province p
                    WHERE s.code = 'AGRICULTURE' AND ss.code = 'VEGETABLE_OTHER_FIELD_CROPS'
                      AND p.code = 'NOR'""")
            try:
                units = await _national_results(_OnePool(conn), *SCOPE, "data")
            except HTTPException as exc:
                pytest.skip("national index not computed here: %s" % exc.detail[:60])
            nor = [u for u in units if u.province == "Northern"]
            assert nor and all(u.state == "not_applicable" and u.note == "Not applicable"
                               for u in nor)
            assert all(u.note is None for u in units if u.province == "Central")
        finally:
            await tr.rollback()
    finally:
        await conn.close()
