"""
National map settings -- client NOTED-22/23 items 3 and 7 (owner, Dec 2026).

    GET    /api/national-map-settings         every setting (public: the map
                                              reads it to hide scopes and to
                                              label provinces)
    POST   /api/national-map-settings         add one        (super administrator)
    DELETE /api/national-map-settings/{id}    remove one     (super administrator)

Two kinds of setting, one table (design/database/schema_national_map_setting_addendum.sql):

  hidden          withhold the national map of a sector / subsector / hazard
                  for now. A switch, not a deletion: the national index is
                  still computed, and the map returns when the row is removed.
  not_assessed /  label a province on the national map where it has no profile
  not_applicable  for the scope, instead of leaving it plain grey.

Tolerant of the table not existing yet (deploy before the addendum): every
reader then behaves as if there were no settings.
"""

from __future__ import annotations

from typing import Literal, Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.deps import CurrentUser, db, require_admin

router = APIRouter(prefix="/national-map-settings", tags=["national-map"])

Setting = Literal["hidden", "not_assessed", "not_applicable"]

LABEL = {"not_assessed": "Not assessed", "not_applicable": "Not applicable"}


class NationalMapSetting(BaseModel):
    id: int
    setting: Setting
    sector: str
    sectorName: str
    subsector: Optional[str] = None
    subsectorName: Optional[str] = None
    hazard: Optional[str] = None
    province: Optional[str] = None
    provinceName: Optional[str] = None
    note: Optional[str] = None


class NationalMapSettingIn(BaseModel):
    setting: Setting
    sector: str
    subsector: Optional[str] = None
    hazard: Optional[str] = None
    province: Optional[str] = None
    note: Optional[str] = None


_SELECT = """
    SELECT n.id, n.setting, s.code AS sector, s.name AS sector_name,
           ss.code AS subsector, ss.name AS subsector_name, h.code AS hazard,
           p.code AS province, p.name AS province_name, n.note
      FROM national_map_setting n
      JOIN sector s ON s.id = n.sector_id
      LEFT JOIN subsector ss ON ss.id = n.subsector_id
      LEFT JOIN hazard_type h ON h.id = n.hazard_type_id
      LEFT JOIN province p ON p.id = n.province_id
"""


def _out(r) -> NationalMapSetting:
    return NationalMapSetting(
        id=r["id"], setting=r["setting"], sector=r["sector"], sectorName=r["sector_name"],
        subsector=r["subsector"], subsectorName=r["subsector_name"], hazard=r["hazard"],
        province=r["province"], provinceName=r["province_name"], note=r["note"])


async def _rows(conn) -> list:
    try:
        return await conn.fetch(_SELECT + " ORDER BY n.setting, s.name, ss.name, h.code, p.name")
    except asyncpg.UndefinedTableError:
        return []


async def hidden_reason(conn, sector: str, subsector: Optional[str],
                        hazard: str) -> Optional[str]:
    """Why this scope's national map is withheld, or None if it is shown. A
    setting with no subsector covers the whole sector; no hazard, every hazard."""
    for r in await _rows(conn):
        if r["setting"] != "hidden" or r["sector"] != sector.upper():
            continue
        if r["subsector"] is not None and r["subsector"] != (subsector or "").upper():
            continue
        if r["hazard"] is not None and r["hazard"] != hazard.lower():
            continue
        return r["note"] or "withheld by the administrator"
    return None


async def province_labels(conn, sector: str, subsector: Optional[str],
                          hazard: str) -> dict[str, str]:
    """province code -> 'not_assessed' | 'not_applicable' for this scope."""
    out: dict[str, str] = {}
    for r in await _rows(conn):
        if r["setting"] == "hidden" or r["sector"] != sector.upper():
            continue
        if r["subsector"] is not None and r["subsector"] != (subsector or "").upper():
            continue
        if r["hazard"] is not None and r["hazard"] != hazard.lower():
            continue
        out[r["province"]] = r["setting"]
    return out


@router.get("", response_model=list[NationalMapSetting])
async def list_settings(pool: asyncpg.Pool = Depends(db)) -> list[NationalMapSetting]:
    async with pool.acquire() as conn:
        return [_out(r) for r in await _rows(conn)]


@router.post("", response_model=NationalMapSetting)
async def add_setting(body: NationalMapSettingIn, pool: asyncpg.Pool = Depends(db),
                      user: CurrentUser = Depends(require_admin)) -> NationalMapSetting:
    if (body.setting == "hidden") != (body.province is None):
        raise HTTPException(400, "'hidden' applies to the whole country (no province); "
                                 "'not_assessed' and 'not_applicable' need a province")
    async with pool.acquire() as conn:
        sid = await conn.fetchval("SELECT id FROM sector WHERE code = $1", body.sector.upper())
        if sid is None:
            raise HTTPException(404, "no sector %r" % body.sector)
        ssid = hid = pid = None
        if body.subsector:
            ssid = await conn.fetchval(
                "SELECT id FROM subsector WHERE code = $1 AND sector_id = $2",
                body.subsector.upper(), sid)
            if ssid is None:
                raise HTTPException(404, "no subsector %r in %s" % (body.subsector, body.sector))
        if body.hazard:
            hid = await conn.fetchval("SELECT id FROM hazard_type WHERE code = $1",
                                      body.hazard.lower())
            if hid is None:
                raise HTTPException(404, "no hazard %r" % body.hazard)
        if body.province:
            pid = await conn.fetchval("SELECT id FROM province WHERE code = $1",
                                      body.province.upper())
            if pid is None:
                raise HTTPException(404, "no province %r" % body.province)
        try:
            new_id = await conn.fetchval(
                """INSERT INTO national_map_setting
                       (setting, sector_id, subsector_id, hazard_type_id, province_id,
                        note, set_by)
                   VALUES ($1, $2, $3, $4, $5, $6, $7) RETURNING id""",
                body.setting, sid, ssid, hid, pid, (body.note or "").strip() or None, user.id)
        except asyncpg.UniqueViolationError:
            raise HTTPException(409, "a setting for this scope already exists; "
                                     "remove it first") from None
        return _out(await conn.fetchrow(_SELECT + " WHERE n.id = $1", new_id))


@router.delete("/{setting_id}")
async def remove_setting(setting_id: int, pool: asyncpg.Pool = Depends(db),
                         user: CurrentUser = Depends(require_admin)) -> dict:
    n = await pool.execute("DELETE FROM national_map_setting WHERE id = $1", setting_id)
    if n.split()[-1] == "0":
        raise HTTPException(404, "no such setting")
    return {"removed": setting_id}
