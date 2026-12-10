"""API de cuenta (sesión web) y administración."""
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import config, creds, db, relay, usage
from .auth import admin_user, csrf, current_user

router = APIRouter(prefix="/api")


def user_view(u) -> dict:
    return {"id": u["id"], "name": u["display_name"], "avatar": u["avatar_url"], "role": u["role"]}


def cred_rows(uid: int) -> list[dict]:
    out = []
    for r in db.q("SELECT id,name,created_at,last_seen FROM credentials "
                  "WHERE user_id=? AND revoked_at IS NULL ORDER BY created_at", (uid,)):
        out.append({"id": r["id"], "name": r["name"], "created_at": r["created_at"],
                    "last_seen": r["last_seen"], "online": r["id"] in relay.pcs})
    return out


@router.get("/me")
async def me(u=Depends(current_user)):
    provs = [r["provider"] for r in db.q("SELECT provider FROM identities WHERE user_id=?", (u["id"],))]
    return {"user": user_view(u), "providers": provs, "credentials": cred_rows(u["id"]),
            "max_credentials": config.MAX_CREDENTIALS,
            "usage": {"bytes_today": usage.user_bytes_today(u["id"]), "quota": usage.quota_for(u["id"])},
            "relay_url": config.BASE_URL}


@router.get("/me/usage")
async def my_usage(days: int = 30, u=Depends(current_user)):
    days = max(1, min(days, 90))
    ids = usage.user_cred_ids(u["id"])
    if not ids:
        return {"days": []}
    marks = ",".join("?" * len(ids))
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - (days - 1) * 86400))
    rows = db.q(f"SELECT day, SUM(bytes) b, SUM(ws_sessions) w, SUM(http_requests) h, SUM(seconds) s "
                f"FROM usage_daily WHERE day>=? AND cred_id IN ({marks}) GROUP BY day ORDER BY day",
                (since, *ids))
    return {"days": [{"day": r["day"], "bytes": r["b"], "sessions": r["w"], "requests": r["h"],
                      "seconds": r["s"]} for r in rows]}


class NewCred(BaseModel):
    name: str = Field(min_length=1, max_length=40)


@router.post("/me/credentials", dependencies=[Depends(csrf)])
async def new_credential(body: NewCred, u=Depends(current_user)):
    if len(cred_rows(u["id"])) >= config.MAX_CREDENTIALS:
        raise HTTPException(409, f"Máximo {config.MAX_CREDENTIALS} claves; revoca alguna")
    cid, key = creds.create(u["id"], body.name.strip())
    return {"id": cid, "key": key}      # la clave solo se muestra ahora; después solo existe su hash



@router.post("/me/credentials/{cid}/pairing", dependencies=[Depends(csrf)])
async def credential_pairing(cid: str, u=Depends(current_user)):
    """Datos de vinculación que registró el PC con esta clave (para el QR). 404 si aún no se ha conectado."""
    r = db.one("SELECT pc_token,pc_name,pc_id,pc_port FROM credentials "
               "WHERE id=? AND user_id=? AND revoked_at IS NULL", (cid, u["id"]))
    if not r or not r["pc_token"]:
        raise HTTPException(404, "El PC aún no se ha conectado con esta clave")
    return {"token": r["pc_token"], "name": r["pc_name"] or "", "id": r["pc_id"] or "", "port": int(r["pc_port"] or 8765)}


@router.delete("/me/credentials/{cid}", dependencies=[Depends(csrf)])
async def revoke_credential(cid: str, u=Depends(current_user)):
    row = db.one("SELECT id FROM credentials WHERE id=? AND user_id=? AND revoked_at IS NULL", (cid, u["id"]))
    if not row:
        raise HTTPException(404, "No existe")
    db.x("UPDATE credentials SET revoked_at=? WHERE id=?", (int(time.time()), cid))
    await relay.kick(cid)
    return {"ok": True}


@router.delete("/me", dependencies=[Depends(csrf)])
async def delete_account(u=Depends(current_user)):
    ids = usage.user_cred_ids(u["id"])
    for cid in ids:
        await relay.kick(cid)
    usage.flush()
    for cid in ids:
        db.x("DELETE FROM usage_daily WHERE cred_id=?", (cid,))
    db.x("DELETE FROM users WHERE id=?", (u["id"],))     # cascada: identidades, sesiones, claves
    return {"ok": True}


# ---------- administración ----------

@router.get("/admin/summary")
async def admin_summary(_=Depends(admin_user)):
    usage.flush()
    day = usage.today()
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 29 * 86400))
    one = lambda sql, a=(): db.one(sql, a)[0] or 0
    return {
        "users": one("SELECT COUNT(*) FROM users"),
        "credentials": one("SELECT COUNT(*) FROM credentials WHERE revoked_at IS NULL"),
        "pcs_online": len(relay.pcs),
        "bytes_today": one("SELECT SUM(bytes) FROM usage_daily WHERE day=?", (day,)),
        "sessions_today": one("SELECT SUM(ws_sessions) FROM usage_daily WHERE day=?", (day,)),
        "downloads_30d": {r["kind"]: r["c"] for r in db.q(
            "SELECT kind, SUM(count) c FROM downloads WHERE day>=? GROUP BY kind", (since,))},
        "default_quota": config.DAILY_BYTES_QUOTA,
    }


@router.get("/admin/users")
async def admin_users(_=Depends(admin_user)):
    usage.flush()
    day = usage.today()
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 29 * 86400))
    rows = db.q("""
      SELECT u.id, u.display_name, u.role, u.banned, u.quota_bytes, u.created_at,
        (SELECT GROUP_CONCAT(provider) FROM identities i WHERE i.user_id=u.id) providers,
        (SELECT COUNT(*) FROM credentials c WHERE c.user_id=u.id AND c.revoked_at IS NULL) creds,
        (SELECT COALESCE(SUM(d.bytes),0) FROM usage_daily d JOIN credentials c ON c.id=d.cred_id
           WHERE c.user_id=u.id AND d.day=?) b_today,
        (SELECT COALESCE(SUM(d.bytes),0) FROM usage_daily d JOIN credentials c ON c.id=d.cred_id
           WHERE c.user_id=u.id AND d.day>=?) b_30
      FROM users u ORDER BY b_30 DESC, u.created_at DESC LIMIT 500""", (day, since))
    return {"users": [dict(r) for r in rows]}


class UserPatch(BaseModel):
    banned: bool | None = None
    quota_bytes: int | None = Field(default=None, ge=0)
    reset_quota: bool = False


@router.patch("/admin/users/{uid}", dependencies=[Depends(csrf)])
async def admin_patch(uid: int, body: UserPatch, admin=Depends(admin_user)):
    target = db.one("SELECT id, role FROM users WHERE id=?", (uid,))
    if not target:
        raise HTTPException(404)
    if body.banned is not None:
        if uid == admin["id"]:
            raise HTTPException(409, "No puedes bloquearte a ti")
        db.x("UPDATE users SET banned=? WHERE id=?", (int(body.banned), uid))
        if body.banned:
            db.x("DELETE FROM sessions WHERE user_id=?", (uid,))
            for cid in usage.user_cred_ids(uid):
                await relay.kick(cid)
    if body.reset_quota:
        db.x("UPDATE users SET quota_bytes=NULL WHERE id=?", (uid,))
    elif body.quota_bytes is not None:
        db.x("UPDATE users SET quota_bytes=? WHERE id=?", (body.quota_bytes, uid))
    return {"ok": True}
