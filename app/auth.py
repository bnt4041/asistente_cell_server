"""Acceso con GitHub o Google (OAuth 2.0, código con PKCE y state). Se guarda solo
(proveedor, id del proveedor), nombre público y avatar: ni correo ni más permisos."""
import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from . import config, db

router = APIRouter()
SESSION_COOKIE = "dash_session"
STATE_COOKIE = "dash_oauth"
SESSION_DAYS = 30


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


PROVIDERS = {
    "github": {
        "id": lambda: config.GITHUB_CLIENT_ID, "secret": lambda: config.GITHUB_CLIENT_SECRET,
        "authorize": "https://github.com/login/oauth/authorize",
        "token": "https://github.com/login/oauth/access_token",
        "scope": "read:user",
    },
    "google": {
        "id": lambda: config.GOOGLE_CLIENT_ID, "secret": lambda: config.GOOGLE_CLIENT_SECRET,
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "scope": "openid profile",
    },
}


def configured(name: str) -> bool:
    p = PROVIDERS[name]
    return bool(p["id"]() and p["secret"]())


async def fetch_profile(name: str, access_token: str) -> tuple[str, str, str]:
    """-> (subject, nombre público, avatar)"""
    async with httpx.AsyncClient(timeout=10) as c:
        if name == "github":
            r = await c.get("https://api.github.com/user", headers={
                "Authorization": f"Bearer {access_token}", "Accept": "application/vnd.github+json"})
            r.raise_for_status()
            d = r.json()
            return str(d["id"]), (d.get("name") or d.get("login") or "GitHub"), d.get("avatar_url") or ""
        r = await c.get("https://openidconnect.googleapis.com/v1/userinfo",
                        headers={"Authorization": f"Bearer {access_token}"})
        r.raise_for_status()
        d = r.json()
        return str(d["sub"]), (d.get("name") or "Google"), d.get("picture") or ""


async def exchange_code(name: str, code: str, verifier: str) -> str:
    p = PROVIDERS[name]
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.post(p["token"], headers={"Accept": "application/json"}, data={
            "client_id": p["id"](), "client_secret": p["secret"](), "code": code,
            "redirect_uri": f"{config.BASE_URL}/auth/{name}/callback",
            "code_verifier": verifier, "grant_type": "authorization_code"})
        r.raise_for_status()
        tok = r.json().get("access_token")
        if not tok:
            raise HTTPException(400, "El proveedor no devolvió acceso")
        return tok


def upsert_user(provider: str, subject: str, name: str, avatar: str) -> int:
    row = db.one("SELECT user_id FROM identities WHERE provider=? AND subject=?", (provider, subject))
    admin = f"{provider}:{subject}" in config.ADMINS
    if row:
        uid = row["user_id"]
        db.x("UPDATE users SET display_name=?, avatar_url=? WHERE id=?", (name[:80], avatar[:300], uid))
    else:
        uid = db.x("INSERT INTO users(display_name,avatar_url,role,created_at) VALUES(?,?,?,?)",
                   (name[:80], avatar[:300], "admin" if admin else "user", int(time.time())))
        db.x("INSERT INTO identities(provider,subject,user_id) VALUES(?,?,?)", (provider, subject, uid))
    if admin:
        db.x("UPDATE users SET role='admin' WHERE id=?", (uid,))
    return uid


def start_session(uid: int) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.x("INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
         (sha(token), uid, now, now + SESSION_DAYS * 86400))
    return token


def cookie_args(max_age: int) -> dict:
    return dict(max_age=max_age, httponly=True, secure=config.SECURE_COOKIE, samesite="lax", path="/")


@router.get("/auth/providers")
async def providers():
    return {n: configured(n) for n in PROVIDERS}


@router.get("/auth/{name}/login")
async def login(name: str):
    if name not in PROVIDERS or not configured(name):
        raise HTTPException(404, "Proveedor no disponible")
    p = PROVIDERS[name]
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    now = int(time.time())
    db.x("DELETE FROM oauth_states WHERE expires_at<?", (now,))
    db.x("INSERT INTO oauth_states(state_hash,provider,verifier,expires_at) VALUES(?,?,?,?)",
         (sha(state), name, verifier, now + 600))
    params = {"client_id": p["id"](), "redirect_uri": f"{config.BASE_URL}/auth/{name}/callback",
              "response_type": "code", "scope": p["scope"], "state": state,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    resp = RedirectResponse(f"{p['authorize']}?{urlencode(params)}", status_code=302)
    resp.set_cookie(STATE_COOKIE, state, **cookie_args(600))
    return resp


@router.get("/auth/{name}/callback")
async def callback(name: str, request: Request, code: str = "", state: str = "", error: str = ""):
    if name not in PROVIDERS or not configured(name):
        raise HTTPException(404, "Proveedor no disponible")
    if error:
        return RedirectResponse("/acceso?error=cancelado", status_code=302)
    cookie = request.cookies.get(STATE_COOKIE, "")
    row = db.one("SELECT verifier, provider, expires_at FROM oauth_states WHERE state_hash=?", (sha(state),)) if state else None
    if not row or not cookie or not secrets.compare_digest(cookie, state) \
            or row["provider"] != name or row["expires_at"] < time.time() or not code:
        return RedirectResponse("/acceso?error=estado", status_code=302)
    db.x("DELETE FROM oauth_states WHERE state_hash=?", (sha(state),))   # un solo uso
    try:
        tok = await exchange_code(name, code, row["verifier"])
        subject, display, avatar = await fetch_profile(name, tok)
    except Exception:
        return RedirectResponse("/acceso?error=proveedor", status_code=302)
    uid = upsert_user(name, subject, display, avatar)
    if db.one("SELECT banned FROM users WHERE id=?", (uid,))["banned"]:
        return RedirectResponse("/acceso?error=bloqueada", status_code=302)
    resp = RedirectResponse("/cuenta", status_code=302)
    resp.set_cookie(SESSION_COOKIE, start_session(uid), **cookie_args(SESSION_DAYS * 86400))
    resp.delete_cookie(STATE_COOKIE, path="/")
    return resp


def current_user(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "No has iniciado sesión")
    row = db.one(
        "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token_hash=? AND s.expires_at>? AND u.banned=0", (sha(token), int(time.time())))
    if not row:
        raise HTTPException(401, "Sesión caducada")
    return row


def admin_user(user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(403, "Solo administradores")
    return user


def csrf(request: Request):
    """Las escrituras exigen una cabecera propia y, si hay Origin, que sea este mismo sitio."""
    if request.headers.get("x-requested-with") != "dash":
        raise HTTPException(403, "Petición no válida")
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Origen no válido")


@router.post("/auth/logout", dependencies=[Depends(csrf)])
async def logout(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.x("DELETE FROM sessions WHERE token_hash=?", (sha(token),))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/")
    return resp
