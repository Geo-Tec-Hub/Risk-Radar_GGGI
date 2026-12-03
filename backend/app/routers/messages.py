"""Provincial administrator <-> super administrator messages (client NOTED-20, item 12).

    GET  /api/messages              mine (provincial admin) / all (super admin)
    POST /api/messages              a provincial admin writes to the super admins
    POST /api/messages/{id}/reply   a super admin answers

Each message and each reply is also e-mailed (never blocking the action).
"""

from __future__ import annotations

from typing import Optional

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.config import get_settings
from app.deps import CurrentUser, db, get_current_user, require_account_admin, require_admin
from app.mailer import notify_in_background, send_mail

router = APIRouter(prefix="/messages", tags=["messages"])


class MessageIn(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=3, max_length=4000)


class ReplyIn(BaseModel):
    reply: str = Field(min_length=1, max_length=4000)


class MessageOut(BaseModel):
    id: int
    fromName: str
    fromEmail: str
    province: Optional[str] = None
    subject: str
    body: str
    createdAt: str
    reply: Optional[str] = None
    repliedBy: Optional[str] = None
    repliedAt: Optional[str] = None


_SELECT = """SELECT m.*, u.full_name, u.email, p.name AS province, r.full_name AS replier
               FROM admin_message m
               JOIN app_user u ON u.id = m.from_user_id
               LEFT JOIN province p ON p.id = m.province_id
               LEFT JOIN app_user r ON r.id = m.replied_by"""


def _out(r) -> MessageOut:
    return MessageOut(
        id=r["id"], fromName=r["full_name"], fromEmail=r["email"], province=r["province"],
        subject=r["subject"], body=r["body"], createdAt=r["created_at"].isoformat(),
        reply=r["reply"], repliedBy=r["replier"],
        repliedAt=r["replied_at"].isoformat() if r["replied_at"] else None)


@router.get("", response_model=list[MessageOut])
async def list_messages(user: CurrentUser = Depends(require_account_admin),
                        pool: asyncpg.Pool = Depends(db)) -> list[MessageOut]:
    if user.is_super_admin():
        rows = await pool.fetch(_SELECT + " ORDER BY m.created_at DESC LIMIT 200")
    else:
        rows = await pool.fetch(_SELECT + " WHERE m.from_user_id = $1 ORDER BY m.created_at DESC LIMIT 200",
                                user.id)
    return [_out(r) for r in rows]


@router.post("", response_model=MessageOut)
async def send(body: MessageIn, user: CurrentUser = Depends(require_account_admin),
               pool: asyncpg.Pool = Depends(db)) -> MessageOut:
    mid = await pool.fetchval(
        """INSERT INTO admin_message (from_user_id, province_id, subject, body)
           VALUES ($1, $2, $3, $4) RETURNING id""",
        user.id, user.province_id, body.subject.strip(), body.body.strip())
    supers = [r["email"] for r in await pool.fetch(
        """SELECT DISTINCT u.email FROM app_user u JOIN user_role ur ON ur.user_id = u.id
             JOIN role r ON r.id = ur.role_id WHERE u.status = 'active' AND r.code = 'admin'""")]
    notify_in_background(send_mail(
        supers, "Climatica: message from %s" % (user.full_name or user.email),
        "%s wrote to the Super Administrator:\n\n%s\n\n%s\n\nReply here: %s/admin/messages\n"
        % (user.full_name or user.email, body.subject, body.body, get_settings().public_url)))
    return _out(await pool.fetchrow(_SELECT + " WHERE m.id = $1", mid))


@router.post("/{message_id}/reply", response_model=MessageOut)
async def reply(message_id: int, body: ReplyIn, admin: CurrentUser = Depends(require_admin),
                pool: asyncpg.Pool = Depends(db)) -> MessageOut:
    m = await pool.fetchrow(_SELECT + " WHERE m.id = $1", message_id)
    if m is None:
        raise HTTPException(404, "no such message")
    await pool.execute(
        "UPDATE admin_message SET reply = $2, replied_by = $3, replied_at = now() WHERE id = $1",
        message_id, body.reply.strip(), admin.id)
    notify_in_background(send_mail(
        [m["email"]], "Climatica: reply to \"%s\"" % m["subject"][:100],
        "The Super Administrator replied:\n\n%s\n\nSee it here: %s/admin/messages\n"
        % (body.reply.strip(), get_settings().public_url)))
    return _out(await pool.fetchrow(_SELECT + " WHERE m.id = $1", message_id))
