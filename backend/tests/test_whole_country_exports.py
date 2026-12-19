"""Whole-country exports (client NOTED-22/23 item 6, Dec 2026).

A data request for the whole country (province ALL, stored as no province)
produces one PDF with a section per province holding a profile -- each keeps
its own provincial index, never merged. The national map PDF is one page of
the whole country. Needs a database with provincial results for Buffalo
farming / drought 2021-2025 in more than one province. Rolled back.
"""

from __future__ import annotations

import asyncio
import os

import asyncpg
import pytest
from fastapi import HTTPException

from app.routers import data_requests, maps

DSN = os.environ.get("DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="DATABASE_URL is not set")


class _Pool:
    """Routers take a pool; hand them one connection inside a transaction."""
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

    def __getattr__(self, name):          # fetch / fetchrow / fetchval / execute
        return getattr(self.conn, name)


async def _with_conn(fn):
    conn = await asyncpg.connect(DSN)
    tr = conn.transaction()
    await tr.start()
    try:
        return await fn(_Pool(conn))
    finally:
        await tr.rollback()
        await conn.close()


def test_whole_country_data_request():
    async def body(pool):
        provinces = await pool.fetchval(
            """SELECT count(DISTINCT vp.province_id) FROM vulnerability_profile vp
                 JOIN subsector ss ON ss.id = vp.subsector_id
                 JOIN hazard_type h ON h.id = vp.hazard_type_id
                WHERE vp.is_active AND ss.code = 'BUFFALO_FARMING' AND h.code = 'drought'""")
        assert provinces > 1
        rid = await pool.fetchval(
            """INSERT INTO data_request (full_name, email, purpose, province_id, sector_code,
                                         subsector_code, hazard_code, period)
               VALUES ('T', 't@example.org', 'testing', NULL, 'LIVESTOCK', 'BUFFALO_FARMING',
                       'drought', '2021-2025') RETURNING id""")
        row = await pool.fetchrow(data_requests._LIST_SQL + " WHERE r.id = $1", rid)
        assert row["province"] == "Whole country"
        name, pdf = await data_requests.build_pdf(pool, rid)
        assert name.startswith("Climatica_data_national_LIVESTOCK-BUFFALO_FARMING_drought")
        assert pdf.startswith(b"%PDF")
        # A single-province request still names its profile.
        one = await pool.fetchval(
            """INSERT INTO data_request (full_name, email, purpose, province_id, sector_code,
                                         subsector_code, hazard_code, period)
               SELECT 'T', 't@example.org', 'testing', id, 'LIVESTOCK', 'BUFFALO_FARMING',
                      'drought', '2021-2025' FROM province WHERE code = 'CEN' RETURNING id""")
        name, _ = await data_requests.build_pdf(pool, one)
        assert name.startswith("Climatica_data_") and "national" not in name
    asyncio.run(_with_conn(body))


def test_national_map_pdf_scope_rules():
    async def body(pool):
        # Half a scope is refused; the community track has no national map.
        with pytest.raises(HTTPException) as e:
            await maps._national_pdf(pool, "2021-2025", "data", ["vulnerability"],
                                     "LIVESTOCK", None, None)
        assert e.value.status_code == 400
        with pytest.raises(HTTPException) as e:
            await maps._national_pdf(pool, "2021-2025", "community", ["vulnerability"],
                                     "LIVESTOCK", "BUFFALO_FARMING", "drought")
        assert e.value.status_code == 400
    asyncio.run(_with_conn(body))


def test_national_map_series():
    """No sector and hazard: every national map with scores, behind a cover
    (NOTED-24 item 3.1). Withheld scopes are left out, not printed."""
    async def body(pool):
        # The local scopes with a national index may all be withheld; lift
        # that inside the rolled-back transaction so pages are printed.
        await pool.execute("DELETE FROM national_map_setting WHERE setting = 'hidden'")
        n = await pool.fetchval(
            """SELECT count(*) FROM vulnerability_result
                WHERE index_scope = 'national' AND source = 'final'
                  AND year_start = 2021 AND year_end = 2025""")
        if not n:
            with pytest.raises(HTTPException) as e:
                await maps._national_pdf(pool, "2021-2025", "final", ["vulnerability"],
                                         None, None, None)
            assert e.value.status_code == 404
            return
        r = await maps._national_pdf(pool, "2021-2025", "final", ["vulnerability"],
                                     None, None, None)
        assert r.body.startswith(b"%PDF")
        assert "national_all-maps_final_2021-2025" in r.headers["content-disposition"]
    asyncio.run(_with_conn(body))
