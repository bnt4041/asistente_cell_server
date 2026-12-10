"""Relé PC <-> móvil. Reenvía sin leer ni guardar el contenido; solo cuenta bytes.

PC  -> wss /pc          X-Puente-Key. Conexión de control (una por clave). El relé envía por ella:
                          {"t":"open","sid":S,"kind":"ws"}
                          {"t":"open","sid":S,"kind":"http","method":"GET","path":P,"headers":{...}}
PC  -> wss /pc/<sid>    X-Puente-Key. Sesión pedida por el relé, emparejada con el móvil.
                          kind=ws  : tubería transparente con el /ws del móvil.
                          kind=http: el PC manda un texto {"status":200,"headers":{...}}, luego tramas
                                     binarias con el cuerpo y cierra.
Móvil -> wss /ws        X-Puente-Key.
Móvil -> GET /api/app/version | /download/asistente.apk | /api/shortcut-icon/<id>

Cierres: 4401 clave no válida o revocada, 4429 bloqueo/cuota/demasiadas sesiones, 4503 PC desconectado,
         4504 el PC no respondió a tiempo, 4409 ya hay un PC con esa clave, 4404 sesión desconocida.
"""
import asyncio
import json
import re
import secrets
import time

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, StreamingResponse

from . import creds, db, usage

router = APIRouter()

MAX_BODY = 64 * 1024 * 1024
MAX_FAILS, BLOCK_SECONDS = 10, 900
OPEN_TIMEOUT = 10
MAX_WS_PER_KEY, MAX_HTTP_PER_KEY = 8, 6
ALLOWED_HTTP = [re.compile(p) for p in (
    r"^/api/app/version$",
    r"^/download/asistente\.apk$",
    r"^/api/shortcut-icon/[A-Za-z0-9_-]{1,64}$",
)]
FORWARD_HEADERS = {"authorization", "accept", "range", "if-none-match"}
BACK_HEADERS = {"content-type", "content-length", "etag", "cache-control", "content-disposition"}

fails: dict[str, list] = {}      # ip -> [fallos, bloqueado_hasta]  (solo en memoria)
pcs: dict[str, "PC"] = {}        # id de credencial -> PC conectado


class PC:
    def __init__(self, ws, cred):
        self.ws, self.cred = ws, cred
        self.pending: dict[str, asyncio.Future] = {}
        self.sockets: set = set()
        self.n_ws = 0
        self.n_http = 0


def client_ip(headers, client) -> str:
    xff = headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[-1].strip()      # lo añade Traefik; lo anterior lo puede falsear el cliente
    return client.host if client else "?"


def check(headers, client):
    """-> (cred, None) o (None, motivo)."""
    ip = client_ip(headers, client)
    f = fails.get(ip)
    if f and f[1] > time.time():
        return None, "bloqueado"
    key = headers.get("x-puente-key", "")
    cred = creds.lookup(key) if key else None
    if not cred:
        f = fails.setdefault(ip, [0, 0.0])
        f[0] += 1
        if f[0] >= MAX_FAILS:
            f[0], f[1] = 0, time.time() + BLOCK_SECONDS
        return None, "clave"
    if usage.over_quota(cred["user_id"]):
        return None, "cuota"
    return cred, None


def reject_code(why: str) -> int:
    return 4401 if why == "clave" else 4429


async def deny(ws, code: int):
    """Rechaza con un código de cierre WebSocket (el cliente lo ve; con un cierre previo al accept solo vería un 403)."""
    try:
        await ws.accept()
        await ws.close(code=code)
    except Exception:
        pass


async def safe_close(ws, code=1000):
    try:
        await ws.close(code=code)
    except Exception:
        pass


async def close_all(pc: PC, code: int):
    for s in list(pc.sockets):
        await safe_close(s, code)
    await safe_close(pc.ws, code)


async def kick(cred_id: str, code: int = 4401):
    pc = pcs.get(cred_id)
    if pc:
        await close_all(pc, code)


async def maintenance():
    """Vuelca contadores, corta a quien supere la cuota y limpia bloqueos caducados."""
    while True:
        await asyncio.sleep(20)
        try:
            usage.flush()
            for pc in list(pcs.values()):
                if usage.over_quota(pc.cred["user_id"]):
                    await close_all(pc, 4429)
            now = time.time()
            for ip in [i for i, f in fails.items() if f[1] < now and f[0] == 0]:
                del fails[ip]
        except Exception:
            pass


@router.get("/health")
async def health():
    return {"ok": True, "pcs": len(pcs)}


_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]{8,256}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9.\-]{1,253}$")


def register(cred_id: str, text: str) -> None:
    """El PC entrega sus datos de vinculación (token, nombre, id, puerto) para generar el QR de la zona personal."""
    try:
        m = json.loads(text)
        if m.get("t") != "register":
            return
        token, name, sid, port = m.get("token"), m.get("name", ""), m.get("id", ""), m.get("port")
        if not isinstance(token, str) or not _TOKEN_RE.match(token) or not isinstance(port, int) or not 1 <= port <= 65535:
            return
        name = name if isinstance(name, str) and _NAME_RE.match(name) else ""
        sid = sid if isinstance(sid, str) and re.match(r"^[A-Za-z0-9]{4,64}$", sid) else ""
        db.x("UPDATE credentials SET pc_token=?, pc_name=?, pc_id=?, pc_port=? WHERE id=?",
             (token, name, sid, str(port), cred_id))
    except ValueError:
        return


@router.websocket("/pc")
async def pc_control(ws: WebSocket):
    cred, why = check(ws.headers, ws.client)
    if not cred:
        await deny(ws, reject_code(why))
        return
    k = cred["id"]
    if k in pcs:
        await deny(ws, 4409)
        return
    await ws.accept()
    pc = pcs[k] = PC(ws, cred)
    if cred["user_id"] is not None:
        creds.touch(k)
    try:
        while True:
            m = await ws.receive()
            if m["type"] == "websocket.disconnect":
                break
            if m.get("text") and cred["user_id"] is not None and len(m["text"]) < 2048:
                register(k, m["text"])
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        if pcs.get(k) is pc:
            del pcs[k]
        for f in pc.pending.values():
            if not f.done():
                f.cancel()


@router.websocket("/pc/{sid}")
async def pc_session(ws: WebSocket, sid: str):
    cred, why = check(ws.headers, ws.client)
    if not cred:
        await deny(ws, reject_code(why))
        return
    pc = pcs.get(cred["id"])
    fut = pc.pending.get(sid) if pc else None
    if not fut or fut.done():
        await deny(ws, 4404)
        return
    await ws.accept()
    done = asyncio.Event()
    fut.set_result((ws, done))
    await done.wait()


async def open_session(pc: PC, msg: dict):
    sid = secrets.token_urlsafe(12)
    fut = asyncio.get_running_loop().create_future()
    pc.pending[sid] = fut
    try:
        await pc.ws.send_text(json.dumps({"t": "open", "sid": sid, **msg}))
        return await asyncio.wait_for(fut, OPEN_TIMEOUT)
    finally:
        pc.pending.pop(sid, None)


async def pump(src, dst, cred_id: str):
    try:
        while True:
            m = await src.receive()
            if m["type"] == "websocket.disconnect":
                return m.get("code", 1000)       # el código de cierre se propaga al otro extremo
            if m.get("text") is not None:
                usage.add(cred_id, bytes=len(m["text"].encode()))
                await dst.send_text(m["text"])
            elif m.get("bytes") is not None:
                usage.add(cred_id, bytes=len(m["bytes"]))
                await dst.send_bytes(m["bytes"])
    except Exception:
        return 1000


@router.websocket("/ws")
async def phone_ws(ws: WebSocket):
    cred, why = check(ws.headers, ws.client)
    if not cred:
        await deny(ws, reject_code(why))
        return
    pc = pcs.get(cred["id"])
    if not pc:
        await deny(ws, 4503)
        return
    if pc.n_ws >= MAX_WS_PER_KEY:
        await deny(ws, 4429)
        return
    await ws.accept()
    pc.n_ws += 1
    pc.sockets.add(ws)
    t0 = time.time()
    pcws = None
    try:
        try:
            pcws, done = await open_session(pc, {"kind": "ws"})
        except (asyncio.TimeoutError, asyncio.CancelledError):
            await safe_close(ws, 4504)
            return
        except Exception:
            await safe_close(ws, 4503)
            return
        pc.sockets.add(pcws)
        usage.add(cred["id"], ws=1)
        a = asyncio.create_task(pump(ws, pcws, cred["id"]))
        b = asyncio.create_task(pump(pcws, ws, cred["id"]))
        finished, _ = await asyncio.wait({a, b}, return_when=asyncio.FIRST_COMPLETED)
        code = 1000
        for t in finished:
            if not t.cancelled() and isinstance(t.result(), int):
                code = t.result()
        if not (code == 1000 or 4000 <= code <= 4999):
            code = 1000
        for t in (a, b):
            t.cancel()
        await safe_close(pcws, code if finished == {a} else 1000)    # el móvil cerró -> el PC recibe su código
        done.set()
        await safe_close(ws, code if finished == {b} else 1000)      # el PC cerró (p. ej. 4401) -> el móvil lo recibe
    finally:
        pc.n_ws -= 1
        pc.sockets.discard(ws)
        if pcws is not None:
            pc.sockets.discard(pcws)
            usage.add(cred["id"], seconds=int(time.time() - t0))


async def serve_http(request: Request, path: str):
    if not any(r.match(path) for r in ALLOWED_HTTP):
        return JSONResponse({"error": "not found"}, 404)
    cred, why = check(request.headers, request.client)
    if not cred:
        return JSONResponse({"error": why}, 403 if why == "clave" else 429)
    pc = pcs.get(cred["id"])
    if not pc:
        return JSONResponse({"error": "pc desconectado"}, 503)
    if pc.n_http >= MAX_HTTP_PER_KEY:
        return JSONResponse({"error": "demasiadas peticiones"}, 429)
    hdrs = {n: v for n, v in request.headers.items() if n in FORWARD_HEADERS}
    pc.n_http += 1
    pcws = None
    released = False

    def release():
        nonlocal released
        if not released:
            released = True
            pc.n_http -= 1
            if pcws is not None:
                pc.sockets.discard(pcws)

    try:
        pcws, done = await open_session(pc, {"kind": "http", "method": "GET", "path": path, "headers": hdrs})
        pc.sockets.add(pcws)
        head = json.loads(await asyncio.wait_for(pcws.receive_text(), 15))
    except Exception:
        release()
        return JSONResponse({"error": "el PC no respondió"}, 504)
    usage.add(cred["id"], http=1)
    out = {n: v for n, v in (head.get("headers") or {}).items() if n.lower() in BACK_HEADERS}
    out["X-Content-Type-Options"] = "nosniff"

    async def body():
        total = 0
        try:
            while True:
                m = await pcws.receive()
                if m["type"] == "websocket.disconnect":
                    return
                data = m.get("bytes")
                if data:
                    total += len(data)
                    usage.add(cred["id"], bytes=len(data))
                    if total > MAX_BODY:
                        return
                    yield data
        except Exception:
            return
        finally:
            await safe_close(pcws)
            done.set()
            release()

    return StreamingResponse(body(), status_code=int(head.get("status", 502)), headers=out)


@router.get("/api/app/version")
async def http_version(request: Request):
    return await serve_http(request, "/api/app/version")


@router.get("/download/asistente.apk")
async def http_apk(request: Request):
    return await serve_http(request, "/download/asistente.apk")


@router.get("/api/shortcut-icon/{icon_id}")
async def http_icon(icon_id: str, request: Request):
    return await serve_http(request, f"/api/shortcut-icon/{icon_id}")
