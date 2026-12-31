"""
Experts' national index values (client request, 31 Dec 2026).

    GET  /api/national-entries?sector=&subsector=&hazard=&period=&dsCode=
                                 how many experts, their average, my own value;
                                 names and values for experts and administrators
    PUT  /api/national-entries        enter or change my value for one division
    POST /api/national-entries/undo      take back my last change
    POST /api/national-entries/withdraw  withdraw my request waiting for approval

On the national Expert map an expert gives a division's H x E directly. The
division's value is the mean over the experts who entered one; where nobody did,
the calculated value is used. An administrator's own value (national_overrides)
wins over both. engine/national.py applies all three.

The rules are those of a provincial assessment (assessments.may_write_track,
NOTED-17): experts work in their own province(s), and what they enter, and what
they undo, waits for the provincial administrator's approval before any map
changes.
"""

from __future__ import annotations

import json
from typing import Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.approval_store import submit_change
from app.deps import CurrentUser, db, get_current_user, get_optional_user
from app.routers.national_overrides import (
    _KEY, NationalOverrideKey, _key, _lock_division, _refresh, _scope, _years)

router = APIRouter(prefix="/national-entries", tags=["national-map"])


class NationalEntryIn(NationalOverrideKey):
    value: float = Field(ge=0.0, le=1.0)
    note: str = Field(min_length=3, max_length=1000)


class NationalEntryUndo(NationalOverrideKey):
    # The entry the expert was shown; refused if it is no longer their latest.
    entryId: int


class NationalEntry(BaseModel):
    name: str
    value: float
    note: str
    enteredAt: str


class MyNationalEntry(BaseModel):
    id: int
    value: float
    note: str
    enteredAt: str
    previousValue: Optional[float]     # what Undo goes back to; None = no value


class WaitingNationalEntry(BaseModel):
    value: Optional[float]             # None: an undo is waiting
    submittedAt: str


class NationalEntryInfo(BaseModel):
    experts: int
    mean: Optional[float]
    # None when the reader may not see who entered values.
    entries: Optional[list[NationalEntry]]
    canEnter: bool
    reason: Optional[str] = None
    needsApproval: bool = False
    mine: Optional[MyNationalEntry] = None
    waiting: Optional[WaitingNationalEntry] = None


class NationalEntryResult(BaseModel):
    ok: bool
    pending: bool = False
    message: str
    refused: list[str] = []


def _may_enter(user: Optional[CurrentUser], province_id: int) -> tuple[bool, Optional[str]]:
    if user is None or not user.has_role("expert"):
        return False, None
    if user.status != "active":
        return False, "your account is not active yet"
    if province_id not in user.provinces:
        return False, "you can enter values for divisions of your own province(s) only"
    return True, None


async def _division(conn, ds_code: str):
    d = await conn.fetchrow("SELECT id, name, province_id FROM ds_division WHERE code = $1",
                            ds_code.upper())
    if d is None:
        raise HTTPException(404, "no DS division %r" % ds_code)
    return d


async def _my_rows(conn, key: tuple, user_id: int) -> list:
    """My newest two entries still standing: the current one, and the one
    Undo would bring back."""
    return await conn.fetch(
        "SELECT id, value, note, entered_at FROM national_expert_entry WHERE " + _KEY +
        " AND user_id = $7 AND undone_at IS NULL ORDER BY id DESC LIMIT 2", *key, user_id)


_WAITING = """status = 'pending' AND source = 'national' AND submitted_by = $1
              AND ds_division_id = $2 AND sector_id = $3 AND subsector_id IS NOT DISTINCT FROM $4
              AND hazard_type_id = $5 AND payload->>'period' = $6"""


def _waiting_args(user: CurrentUser, div_id: int, sc: dict, period: str) -> tuple:
    return user.id, div_id, sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"], period


async def _withdraw_waiting(conn, args: tuple, note: str) -> int:
    r = await conn.execute(
        "UPDATE pending_change SET status = 'cancelled', decided_by = $1, decided_at = now(), "
        "decision_note = $7 WHERE " + _WAITING, *args, note)
    return int(r.split()[-1])


@router.get("", response_model=NationalEntryInfo)
async def info(
    sector: str, hazard: str, dsCode: str,
    period: str = Query(..., pattern=r"^\d{4}-\d{4}$"), subsector: Optional[str] = None,
    pool: asyncpg.Pool = Depends(db),
    user: Optional[CurrentUser] = Depends(get_optional_user),
) -> NationalEntryInfo:
    y0, y1 = _years(period)
    async with pool.acquire() as conn:
        sc = await _scope(conn, sector, subsector, hazard)
        div = await _division(conn, dsCode)
        key = _key(div["id"], sc, y0, y1)
        rows = await conn.fetch(
            """SELECT c.value, c.note, c.entered_at, u.full_name FROM (
                   SELECT DISTINCT ON (user_id) user_id, value, note, entered_at
                     FROM national_expert_entry
                    WHERE """ + _KEY + """ AND undone_at IS NULL
                    ORDER BY user_id, id DESC) c
                 JOIN app_user u ON u.id = c.user_id
                ORDER BY u.full_name""", *key)
        can, reason = _may_enter(user, div["province_id"])
        mine = await _my_rows(conn, key, user.id) if can else []
        waiting = await conn.fetchrow(
            "SELECT kind, payload, submitted_at FROM pending_change WHERE " + _WAITING +
            " ORDER BY id DESC LIMIT 1",
            *_waiting_args(user, div["id"], sc, period)) if can else None
    names = user is not None and any(
        user.has_role(r) for r in ("expert", "admin", "province_admin"))
    payload = waiting["payload"] if waiting else None
    payload = json.loads(payload) if isinstance(payload, str) else payload
    return NationalEntryInfo(
        experts=len(rows), mean=sum(r["value"] for r in rows) / len(rows) if rows else None,
        entries=[NationalEntry(name=r["full_name"], value=r["value"], note=r["note"],
                               enteredAt=r["entered_at"].isoformat()) for r in rows]
        if names else None,
        canEnter=can, reason=reason,
        needsApproval=can and not user.approves_own_changes(div["province_id"]),
        mine=MyNationalEntry(
            id=mine[0]["id"], value=mine[0]["value"], note=mine[0]["note"],
            enteredAt=mine[0]["entered_at"].isoformat(),
            previousValue=mine[1]["value"] if len(mine) > 1 else None) if mine else None,
        waiting=WaitingNationalEntry(
            value=payload.get("value"),
            submittedAt=waiting["submitted_at"].isoformat()) if waiting else None)


async def _national_row(conn, key: tuple) -> Optional[dict]:
    """The division on the national Expert map, as the Approvals page shows it."""
    r = await conn.fetchrow(
        "SELECT hazard_index, exposure_index, vulnerability_index, method "
        "FROM vulnerability_result WHERE " + _KEY +
        " AND source = 'expert' AND index_scope = 'national'", *key)
    if r is None:
        return None
    m = r["method"]
    m = json.loads(m) if isinstance(m, str) else (m or {})
    set_ = m.get("national_override") or m.get("national_experts")
    v = r["vulnerability_index"]
    absent = bool(m.get("sector_absent"))
    from app.routers.assessments import _band
    return {"hazard": None if set_ else r["hazard_index"],
            "exposure": None if set_ else r["exposure_index"],
            "raw": set_["value"] if set_ else r["hazard_index"] * r["exposure_index"],
            "score": None if absent else v,
            "category": "sector not present" if absent else _band(v)}


async def _submit(conn, kind: str, summary: str, body, user, div, sc, key: tuple, apply) -> None:
    """Send a change for approval with the values before and after it, the
    latter from applying it and rolling back. It replaces my earlier request
    for the same division, so two can never be approved in the wrong order."""
    from app.routers.assessments import _OneConn
    before = await _national_row(conn, key)
    tr = conn.transaction()
    await tr.start()
    try:
        await apply(_OneConn(conn), body, user)
        after = await _national_row(conn, key)
    finally:
        await tr.rollback()
    async with conn.transaction():
        await _withdraw_waiting(conn, _waiting_args(user, div["id"], sc, body.period),
                                "replaced by a newer request")
        await submit_change(
            conn, kind=kind, province_id=div["province_id"], user=user,
            summary="%s %s -- %s%s / %s" % (summary, div["name"], body.sector,
                                            "/" + body.subsector if body.subsector else "",
                                            body.hazard),
            payload={**body.model_dump(), "preview": {"before": before, "after": after}},
            division_id=div["id"], prof=sc, source="national")


async def _open(conn, body: NationalOverrideKey, user: CurrentUser):
    y0, y1 = _years(body.period)
    sc = await _scope(conn, body.sector, body.subsector, body.hazard)
    div = await _division(conn, body.dsCode)
    ok, reason = _may_enter(user, div["province_id"])
    if not ok:
        raise HTTPException(403, reason or "national values are entered by experts")
    if not await conn.fetchval(
            """SELECT 1 FROM vulnerability_profile
                WHERE is_active AND province_id = $1 AND sector_id = $2
                  AND subsector_id IS NOT DISTINCT FROM $3 AND hazard_type_id = $4""",
            div["province_id"], sc["sector_id"], sc["subsector_id"], sc["hazard_type_id"]):
        raise HTTPException(409, "this sector and hazard is not assessed in that province")
    return sc, div, _key(div["id"], sc, y0, y1), y0, y1


async def apply_entry(pool, body: NationalEntryIn, user: CurrentUser) -> list[str]:
    async with pool.acquire() as conn:
        sc, _, key, y0, y1 = await _open(conn, body, user)
        async with conn.transaction():
            await _lock_division(conn, body.dsCode)
            mine = await _my_rows(conn, key, user.id)
            # Saving the same thing twice is not a change to undo.
            if not mine or (mine[0]["value"], mine[0]["note"]) != (body.value, body.note.strip()):
                await conn.execute(
                    """INSERT INTO national_expert_entry (ds_division_id, sector_id, subsector_id,
                           hazard_type_id, year_start, year_end, user_id, value, note)
                       VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)""",
                    *key, user.id, body.value, body.note.strip())
            return await _refresh(conn, sc, y0, y1)


async def apply_undo(pool, body: NationalEntryUndo, user: CurrentUser) -> list[str]:
    async with pool.acquire() as conn:
        sc, _, key, y0, y1 = await _open(conn, body, user)
        async with conn.transaction():
            await _lock_division(conn, body.dsCode)
            await _check_latest(conn, key, body, user)
            await conn.execute("UPDATE national_expert_entry SET undone_at = now() WHERE id = $1",
                               body.entryId)
            return await _refresh(conn, sc, y0, y1)


async def _check_latest(conn, key: tuple, body: NationalEntryUndo, user: CurrentUser) -> None:
    mine = await _my_rows(conn, key, user.id)
    if not mine:
        raise HTTPException(404, "you have no value to undo for that division")
    if mine[0]["id"] != body.entryId:
        raise HTTPException(409, "Your value was changed in the meantime. "
                                 "Check the current value, then undo.")


@router.put("", response_model=NationalEntryResult)
async def enter(body: NationalEntryIn, pool: asyncpg.Pool = Depends(db),
                user: CurrentUser = Depends(get_current_user)) -> NationalEntryResult:
    if len(body.note.strip()) < 3:
        raise HTTPException(422, "give a reason of at least 3 characters")
    async with pool.acquire() as conn:
        sc, div, key, _, _ = await _open(conn, body, user)
        if not user.approves_own_changes(div["province_id"]):
            await _submit(conn, "national_entry", "National index value %g for" % body.value,
                          body, user, div, sc, key, apply_entry)
            return NationalEntryResult(ok=True, pending=True, message=(
                "Sent to the provincial administrator for approval. "
                "The map changes once it is approved."))
    return NationalEntryResult(ok=True, refused=await apply_entry(pool, body, user),
                               message="Saved. The national maps were re-derived.")


@router.post("/undo", response_model=NationalEntryResult)
async def undo(body: NationalEntryUndo, pool: asyncpg.Pool = Depends(db),
               user: CurrentUser = Depends(get_current_user)) -> NationalEntryResult:
    async with pool.acquire() as conn:
        sc, div, key, _, _ = await _open(conn, body, user)
        await _check_latest(conn, key, body, user)
        if not user.approves_own_changes(div["province_id"]):
            await _submit(conn, "national_entry_undo", "Undo: take back the last national "
                          "index value for", body, user, div, sc, key, apply_undo)
            return NationalEntryResult(ok=True, pending=True, message=(
                "Undo sent to the provincial administrator for approval."))
    return NationalEntryResult(ok=True, refused=await apply_undo(pool, body, user),
                               message="Undone. The national maps were re-derived.")


@router.post("/withdraw", response_model=NationalEntryResult)
async def withdraw(body: NationalOverrideKey, pool: asyncpg.Pool = Depends(db),
                   user: CurrentUser = Depends(get_current_user)) -> NationalEntryResult:
    """Take back my request while it still waits for approval."""
    async with pool.acquire() as conn:
        sc = await _scope(conn, body.sector, body.subsector, body.hazard)
        div = await _division(conn, body.dsCode)
        if not await _withdraw_waiting(conn, _waiting_args(user, div["id"], sc, body.period),
                                       "withdrawn with Undo"):
            raise HTTPException(404, "nothing of yours is waiting for that division")
    return NationalEntryResult(ok=True, message="Your request has been withdrawn.")
