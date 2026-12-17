"""
National H x E override -- client NOTED-22/23 item 4 (owner, Dec 2026).

    GET    /api/national-overrides?sector=&subsector=&hazard=&period=
                                   the overrides of one scope and period (admin)
    PUT    /api/national-overrides  set one division's national H x E (admin)
    DELETE /api/national-overrides  remove it again                  (admin)

The national map rescales each division's provincial H x E across the whole
country. For some scopes that does not match earlier findings (the client's
example: Human Settlements flood), so the super administrator may set H x E
for a division on the national map directly. The value replaces the
provincial product in the national computation only (engine/national.py,
Expert and Final bases); the provincial maps and their calculations never read
it. Every write re-derives that scope's Expert and Final national maps at once,
so the map shows the change without a separate "Compute national index".
"""

from __future__ import annotations

from typing import Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.deps import CurrentUser, db, require_admin
from app.engine.national import NationalRefusal, clear_national, compute_national

router = APIRouter(prefix="/national-overrides", tags=["national-map"])

OVERRIDE_BASES = ("expert", "final")


class NationalOverride(BaseModel):
    dsCode: str
    dsDivision: str
    province: str
    value: float
    note: str
    setBy: Optional[str] = None
    setAt: str


class NationalOverrideIn(BaseModel):
    sector: str
    subsector: Optional[str] = None
    hazard: str
    period: str = Field(pattern=r"^\d{4}-\d{4}$")
    dsCode: str
    value: float = Field(ge=0.0, le=1.0)
    note: str = Field(min_length=3, max_length=1000)


class NationalOverrideKey(BaseModel):
    sector: str
    subsector: Optional[str] = None
    hazard: str
    period: str = Field(pattern=r"^\d{4}-\d{4}$")
    dsCode: str


class NationalOverrideResult(BaseModel):
    ok: bool
    refused: list[str] = []


async def _scope(conn, sector: str, subsector: Optional[str], hazard: str) -> dict:
    sc = await conn.fetchrow(
        """SELECT s.id AS sector_id, ss.id AS subsector_id, h.id AS hazard_type_id,
                  s.code AS sector, ss.code AS subsector, h.code AS hazard
             FROM sector s
             LEFT JOIN subsector ss ON ss.sector_id = s.id AND ss.code = $2
             JOIN hazard_type h ON h.code = $3
            WHERE s.code = $1""",
        sector.upper(), subsector.upper() if subsector else None, hazard.lower())
    if sc is None or (subsector and sc["subsector_id"] is None):
        raise HTTPException(404, "no such sector / subsector / hazard")
    return dict(sc)


def _years(period: str) -> tuple[int, int]:
    y0, y1 = (int(x) for x in period.split("-"))
    return y0, y1


async def _refresh(conn, sc: dict, y0: int, y1: int) -> list[str]:
    """Re-derive this scope's Expert and Final national maps."""
    refused = []
    for basis in OVERRIDE_BASES:
        r = await compute_national(conn, sc, y0, y1, basis)
        if isinstance(r, NationalRefusal):
            await clear_national(conn, sc, y0, y1, basis)
            refused.append(str(r))
    return refused


@router.get("", response_model=list[NationalOverride])
async def list_overrides(
    sector: str, hazard: str, period: str = Query(..., pattern=r"^\d{4}-\d{4}$"),
    subsector: Optional[str] = None,
    pool: asyncpg.Pool = Depends(db), user: CurrentUser = Depends(require_admin),
) -> list[NationalOverride]:
    y0, y1 = _years(period)
    async with pool.acquire() as conn:
        sc = await _scope(conn, sector, subsector, hazard)
        rows = await conn.fetch(
            """SELECT d.code, d.name, p.name AS province, o.raw_product, o.note,
                      u.full_name, o.set_at
                 FROM national_override o
                 JOIN ds_division d ON d.id = o.ds_division_id
                 JOIN province p ON p.id = d.province_id
                 LEFT JOIN app_user u ON u.id = o.set_by
                WHERE o.sector_id = $1 AND o.subsector_id IS NOT DISTINCT FROM $2
                  AND o.hazard_type_id = $3 AND o.year_start = $4 AND o.year_end = $5
                ORDER BY p.name, d.name""",
            sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"], y0, y1)
    return [NationalOverride(dsCode=r["code"], dsDivision=r["name"], province=r["province"],
                             value=r["raw_product"], note=r["note"], setBy=r["full_name"],
                             setAt=r["set_at"].isoformat()) for r in rows]


@router.put("", response_model=NationalOverrideResult)
async def set_override(body: NationalOverrideIn, pool: asyncpg.Pool = Depends(db),
                       user: CurrentUser = Depends(require_admin)) -> NationalOverrideResult:
    y0, y1 = _years(body.period)
    async with pool.acquire() as conn:
        sc = await _scope(conn, body.sector, body.subsector, body.hazard)
        div = await conn.fetchval("SELECT id FROM ds_division WHERE code = $1",
                                  body.dsCode.upper())
        if div is None:
            raise HTTPException(404, "no DS division %r" % body.dsCode)
        async with conn.transaction():
            await conn.execute(
                """INSERT INTO national_override (ds_division_id, sector_id, subsector_id,
                       hazard_type_id, year_start, year_end, raw_product, note, set_by)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                   ON CONFLICT (ds_division_id, sector_id, COALESCE(subsector_id, 0),
                                hazard_type_id, year_start, year_end)
                   DO UPDATE SET raw_product = EXCLUDED.raw_product, note = EXCLUDED.note,
                                 set_by = EXCLUDED.set_by, set_at = now()""",
                div, sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"], y0, y1,
                body.value, body.note.strip(), user.id)
            refused = await _refresh(conn, sc, y0, y1)
    return NationalOverrideResult(ok=True, refused=refused)


@router.delete("", response_model=NationalOverrideResult)
async def remove_override(body: NationalOverrideKey, pool: asyncpg.Pool = Depends(db),
                          user: CurrentUser = Depends(require_admin)) -> NationalOverrideResult:
    y0, y1 = _years(body.period)
    async with pool.acquire() as conn:
        sc = await _scope(conn, body.sector, body.subsector, body.hazard)
        async with conn.transaction():
            n = await conn.execute(
                """DELETE FROM national_override o USING ds_division d
                    WHERE d.id = o.ds_division_id AND d.code = $1
                      AND o.sector_id = $2 AND o.subsector_id IS NOT DISTINCT FROM $3
                      AND o.hazard_type_id = $4 AND o.year_start = $5 AND o.year_end = $6""",
                body.dsCode.upper(), sc["sector_id"], sc["subsector_id"],
                sc["hazard_type_id"], y0, y1)
            if n.split()[-1] == "0":
                raise HTTPException(404, "no override for that division")
            refused = await _refresh(conn, sc, y0, y1)
    return NationalOverrideResult(ok=True, refused=refused)
