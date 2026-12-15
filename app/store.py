"""Tienda de APPs de la comunidad.

Cualquier persona con cuenta sube un .zip con su APP (`app.json` + código Python). El servidor lo revisa
(estructura, manifiesto, sintaxis, análisis estático) y lo **reempaqueta** de forma limpia: lo que se
revisa es exactamente lo que se sirve. Una persona administradora lo aprueba antes de que sea público.
El asistente de escritorio lee `/store/index.json` (mismo formato que su catálogo) y vuelve a revisar
el paquete al instalarlo, comprobando además el SHA-256 que publica el índice.
"""
import hashlib
import io
import json
import re
import shutil
import stat
import time
import zipfile
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import config, db
from .applint import lint_source
from .auth import admin_user, csrf, current_user

MAX_ZIP_BYTES = 5 * 1024 * 1024
MAX_UNPACKED_BYTES = 20 * 1024 * 1024
MAX_FILES = 200
ALLOWED_EXT = frozenset({".py", ".json", ".md", ".txt", ".png", ".svg", ".jpg", ".jpeg", ".webp"})
BLOCKED_EXT = frozenset({
    ".exe", ".dll", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".pyd", ".so", ".dylib", ".sh", ".lnk",
    ".scr", ".com", ".jar", ".apk", ".pyc",
})
ID_RE = re.compile(r"^[a-z][a-z0-9_-]{2,29}$")
VERSION_RE = re.compile(r"^\d{1,4}(\.\d{1,4}){0,3}([-+][0-9A-Za-z.-]{1,20})?$")
ENTRY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,60}\.py$")
HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
RESERVED = frozenset({"translator", "traductor", "office", "teams", "asistente", "dash", "launcher", "settings", "system"})
SETTING_TYPES = ("select", "text", "number", "bool", "ai_model")

# Mismos permisos que entiende el asistente (appsys/manifest.py)
PERMISSIONS = {
    "audio.pc": "Escuchar el sonido que sale por los altavoces del PC",
    "audio.mic": "Escuchar el micrófono del PC",
    "audio.phone": "Escuchar el micrófono del móvil",
    "stt": "Convertir voz en texto en el PC (Whisper local)",
    "ai": "Enviar texto a la IA generativa que hayas elegido",
    "network": "Acceder a los sitios web que declare",
    "notify": "Enviar avisos al móvil",
    "idle": "Mostrar iconos y textos cortos bajo el reloj del móvil en reposo",
    "office": "Leer correos sin leer y reuniones de Outlook, y abrir enlaces de Teams",
    "teams": "Ver y controlar tu reunión de Teams (micro, cámara, mano, colgar)",
    "teams.chat": "Leer de Windows los avisos que muestra Teams",
}

router = APIRouter()


class StoreError(ValueError):
    """El paquete no es válido."""


# --- validación y reempaquetado ----------------------------------------------------------------

def _text(data: dict, key: str, limit: int, *, required: bool = False, default: str = "") -> str:
    value = data.get(key, default)
    if value is None:
        value = default
    if not isinstance(value, str):
        raise StoreError(f"«{key}» debe ser un texto")
    value = value.strip()
    if required and not value:
        raise StoreError(f"Falta «{key}» en app.json")
    if len(value) > limit:
        raise StoreError(f"«{key}» es demasiado largo (máximo {limit} caracteres)")
    if any(ord(c) < 32 and c != "\n" for c in value):
        raise StoreError(f"«{key}» tiene caracteres no permitidos")
    return value


def parse_manifest(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise StoreError("app.json debe ser un objeto JSON")
    app_id = _text(raw, "id", 30, required=True)
    if not ID_RE.match(app_id):
        raise StoreError("«id»: de 3 a 30 caracteres, minúsculas, números, - o _, empezando por letra")
    if raw.get("api", 1) != 1:
        raise StoreError("Esta tienda solo admite APPs de la API 1")
    version = _text(raw, "version", 30, required=True)
    if not VERSION_RE.match(version):
        raise StoreError("«version» debe parecerse a 1.0.0")
    entry = _text(raw, "entry", 60, default="main.py")
    if not ENTRY_RE.match(entry) or ".." in entry or "//" in entry:
        raise StoreError("«entry» debe ser un fichero .py dentro de la carpeta de la APP")
    perms = raw.get("permissions", [])
    if not isinstance(perms, list) or not all(isinstance(p, str) for p in perms):
        raise StoreError("«permissions» debe ser una lista de textos")
    unknown = [p for p in perms if p not in PERMISSIONS]
    if unknown:
        raise StoreError(f"Permisos desconocidos: {', '.join(unknown)}")
    network = raw.get("network", [])
    if not isinstance(network, list) or len(network) > 10 or not all(isinstance(h, str) for h in network):
        raise StoreError("«network» debe ser una lista de hasta 10 dominios")
    hosts = [h.strip().lower() for h in network]
    if any(not HOST_RE.match(h) for h in hosts):
        raise StoreError("«network» solo admite nombres de dominio (api.ejemplo.com)")
    if bool(hosts) != ("network" in perms):
        raise StoreError("El permiso «network» y la lista «network» van juntos: uno no puede ir sin el otro")
    settings = raw.get("settings", [])
    if not isinstance(settings, list) or len(settings) > 20 or not all(
            isinstance(s, dict) and s.get("type") in SETTING_TYPES and isinstance(s.get("key"), str) for s in settings):
        raise StoreError("«settings» no es válido (hasta 20 ajustes con key y type)")
    homepage = _text(raw, "homepage", 200)
    if homepage and not homepage.lower().startswith("https://"):
        raise StoreError("«homepage» debe ser una dirección https")
    return {
        "id": app_id, "name": _text(raw, "name", 40, required=True), "version": version, "entry": entry,
        "description": _text(raw, "description", 400), "author": _text(raw, "author", 60),
        "icon": _text(raw, "icon", 30, default="▦"), "homepage": homepage,
        "permissions": list(dict.fromkeys(perms)), "network": hosts,
    }


def _clean_name(name: str) -> str | None:
    name = name.replace("\\", "/")
    if name.endswith("/"):
        return None
    path = PurePosixPath(name)
    if path.is_absolute() or re.match(r"^[A-Za-z]:", name) or any(p in ("..", "") or ":" in p for p in path.parts):
        raise StoreError(f"Ruta no permitida en el paquete: {name}")
    return str(path)


def normalize(data: bytes) -> tuple[dict[str, bytes], dict]:
    """Zip subido -> (ficheros limpios, información). Lanza `StoreError` si no es válido."""
    if len(data) > MAX_ZIP_BYTES:
        raise StoreError(f"El zip es demasiado grande (máximo {MAX_ZIP_BYTES // 1024 // 1024} MB)")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise StoreError("No es un zip válido") from exc
    entries = [i for i in archive.infolist() if not i.is_dir()]
    if len(entries) > MAX_FILES:
        raise StoreError(f"Demasiados ficheros (máximo {MAX_FILES})")
    if sum(i.file_size for i in entries) > MAX_UNPACKED_BYTES:
        raise StoreError("El contenido descomprimido es demasiado grande")
    names: dict[str, zipfile.ZipInfo] = {}
    for info in entries:
        if stat.S_ISLNK(info.external_attr >> 16):
            raise StoreError(f"Enlace simbólico en el paquete: {info.filename}")
        name = _clean_name(info.filename)
        if name is None:
            continue
        if name in names:
            raise StoreError(f"Fichero repetido en el paquete: {name}")
        names[name] = info
    prefix = ""
    if "app.json" not in names:                      # una carpeta raíz («mi-app/») se quita
        tops = {n.split("/", 1)[0] for n in names if "/" in n}
        if len(tops) == 1 and all("/" in n for n in names):
            prefix = tops.pop() + "/"
    files: dict[str, bytes] = {}
    for name, info in names.items():
        if not name.startswith(prefix):
            continue
        rel = name[len(prefix):]
        ext = PurePosixPath(rel).suffix.lower()
        if ext in BLOCKED_EXT:
            raise StoreError(f"El paquete contiene un fichero ejecutable o de script no permitido: {rel}")
        if ext not in ALLOWED_EXT or rel.startswith(".") or "/." in rel or "__pycache__" in rel:
            continue
        files[rel] = archive.read(info)
    if "app.json" not in files:
        raise StoreError("Falta app.json en la raíz de la APP")
    try:
        manifest = parse_manifest(json.loads(files["app.json"].decode("utf-8-sig")))
    except (ValueError, UnicodeDecodeError) as exc:
        if isinstance(exc, StoreError):
            raise
        raise StoreError("app.json no es un JSON válido") from exc
    if manifest["entry"] not in files:
        raise StoreError(f"No existe el fichero de entrada «{manifest['entry']}»")
    modules = frozenset(PurePosixPath(n).stem for n in files if n.endswith(".py") and "/" not in n)
    issues: list[str] = []
    for name, blob in sorted(files.items()):
        if not name.endswith(".py"):
            continue
        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise StoreError(f"{name} no está en UTF-8") from exc
        report = lint_source(text, filename=name, local_modules=modules)
        if not report.ok:
            raise StoreError(f"{name} no se puede analizar: {report.issues[0]['message'] if report.issues else 'error'}")
        issues += [f"{name}:{i['line']} — {i['message']}" for i in report.issues]
    manifest["level"] = "advanced" if issues else "safe"
    manifest["issues"] = issues[:40]
    return files, manifest


def pack(files: dict[str, bytes]) -> bytes:
    """Zip determinista: el mismo contenido da siempre el mismo SHA-256."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=(2024, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, files[name])
    return out.getvalue()


# --- almacén --------------------------------------------------------------------------------------

def vkey(version: str) -> tuple:
    nums = [int(n) for n in re.findall(r"\d+", version.split("-")[0].split("+")[0])][:4]
    return tuple(nums + [0] * (4 - len(nums)))


def zip_path(app_id: str, version: str) -> Path:
    return config.STORE_DIR / app_id / f"{version}.zip"


def publish(user, data: bytes) -> dict:
    """Valida y guarda una versión nueva. Las de administradores se aprueban solas."""
    files, info = normalize(data)
    app_id, version = info["id"], info["version"]
    if app_id in RESERVED:
        raise StoreError(f"«{app_id}» es un nombre reservado: elige otro id")
    app = db.one("SELECT owner_id FROM store_apps WHERE id=?", (app_id,))
    if app and app["owner_id"] != user["id"]:
        raise StoreError(f"El id «{app_id}» ya lo usa otra persona: elige otro")
    if not app:
        mine = db.one("SELECT COUNT(*) c FROM store_apps WHERE owner_id=?", (user["id"],))["c"]
        if mine >= config.STORE_MAX_APPS:
            raise StoreError(f"Has llegado al máximo de {config.STORE_MAX_APPS} APPs: elimina alguna")
    recent = db.one("SELECT COUNT(*) c FROM store_versions v JOIN store_apps a ON a.id=v.app_id "
                    "WHERE a.owner_id=? AND v.created_at>?", (user["id"], int(time.time()) - 86400))["c"]
    if recent >= config.STORE_UPLOADS_PER_DAY and user["role"] != "admin":
        raise StoreError("Has subido demasiadas versiones hoy: inténtalo mañana")
    old = db.one("SELECT status FROM store_versions WHERE app_id=? AND version=?", (app_id, version))
    if old and old["status"] == "approved":
        raise StoreError(f"La versión {version} ya está publicada: sube el cambio con un número de versión mayor")
    blob = pack(files)
    status = "approved" if user["role"] == "admin" else "pending"
    path = zip_path(app_id, version)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    now = int(time.time())
    if not app:
        db.x("INSERT INTO store_apps(id,owner_id,created_at) VALUES(?,?,?)", (app_id, user["id"], now))
    db.x("INSERT OR REPLACE INTO store_versions(app_id,version,name,description,author,icon,homepage,permissions,network,"
         "level,issues,sha256,size,status,note,created_at,reviewed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
         (app_id, version, info["name"], info["description"], info["author"], info["icon"], info["homepage"],
          json.dumps(info["permissions"]), json.dumps(info["network"]), info["level"], json.dumps(info["issues"]),
          hashlib.sha256(blob).hexdigest(), len(blob), status, "", now, now if status == "approved" else None))
    return {"id": app_id, "version": version, "status": status, "level": info["level"], "issues": info["issues"]}


def purge_files(app_id: str) -> None:
    shutil.rmtree(config.STORE_DIR / app_id, ignore_errors=True)


def purge_user(uid: int) -> None:
    """Al borrar una cuenta desaparecen sus APPs (la base de datos lo hace en cascada; aquí, los ficheros)."""
    for r in db.q("SELECT id FROM store_apps WHERE owner_id=?", (uid,)):
        purge_files(r["id"])


def _view(r, owner: str = "") -> dict:
    return {"id": r["app_id"], "version": r["version"], "name": r["name"], "description": r["description"],
            "author": r["author"], "icon": r["icon"], "homepage": r["homepage"],
            "permissions": [{"id": p, "text": PERMISSIONS.get(p, p)} for p in json.loads(r["permissions"])],
            "network": json.loads(r["network"]), "level": r["level"], "size": r["size"], "sha256": r["sha256"],
            "updated": r["reviewed_at"] or r["created_at"], "publisher": owner}


def latest_approved() -> list[dict]:
    best: dict[str, tuple] = {}
    rows = db.q("SELECT v.*, a.downloads, u.display_name owner FROM store_versions v JOIN store_apps a ON a.id=v.app_id "
                "JOIN users u ON u.id=a.owner_id WHERE v.status='approved'")
    for r in rows:
        cur = best.get(r["app_id"])
        if cur is None or vkey(r["version"]) > vkey(cur["version"]):
            best[r["app_id"]] = r
    out = [{**_view(r, r["owner"]), "downloads": r["downloads"]} for r in best.values()]
    return sorted(out, key=lambda a: (-a["downloads"], a["name"].lower()))


def read_sources(app_id: str, version: str) -> dict[str, str]:
    path = zip_path(app_id, version)
    if not path.is_file():
        raise HTTPException(404, "No existe")
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n).decode("utf-8", errors="replace") for n in sorted(z.namelist()) if n.endswith((".py", ".json"))}


# --- rutas públicas ---------------------------------------------------------------------------------

@router.get("/store/index.json", include_in_schema=False)
async def index():
    """Catálogo en el formato que lee el asistente de escritorio."""
    apps = []
    for a in latest_approved():
        apps.append({
            "id": a["id"], "name": a["name"], "version": a["version"], "description": a["description"],
            "author": a["publisher"] or a["author"], "icon": a["icon"], "subdir": "",
            "repo": f"{config.BASE_URL}/store/zip/{a['id']}/{a['version']}.zip", "sha256": a["sha256"],
            "permissions": [p["id"] for p in a["permissions"]], "community": True,
        })
    return JSONResponse({"apps": apps}, headers={"Cache-Control": "public, max-age=60"})


@router.get("/store/zip/{app_id}/{version}.zip", include_in_schema=False)
async def download(app_id: str, version: str):
    if not ID_RE.match(app_id) or not VERSION_RE.match(version):
        raise HTTPException(404, "No existe")
    row = db.one("SELECT 1 FROM store_versions WHERE app_id=? AND version=? AND status='approved'", (app_id, version))
    path = zip_path(app_id, version)
    if not row or not path.is_file():
        raise HTTPException(404, "No existe")
    db.x("UPDATE store_apps SET downloads=downloads+1 WHERE id=?", (app_id,))
    return FileResponse(path, media_type="application/zip", filename=f"{app_id}-{version}.zip")


# APPs que ya trae el asistente de serie (no se descargan: solo se muestran para que se sepa que existen)
BUILTIN = [
    {"id": "traductor", "name": "Traductor", "icon": "🌐",
     "description": "Traduce en directo lo que suena en el PC, el micrófono del PC o el del móvil. La voz se reconoce en tu PC con Whisper y solo el texto se traduce con la IA que elijas (nube o modelo local).",
     "permissions": ["audio.pc", "audio.mic", "audio.phone", "stt", "ai"]},
    {"id": "office", "name": "Office y Teams", "icon": "🗓",
     "description": "Correos sin leer y reuniones de Outlook en el móvil, y control de tu reunión de Teams (micro, cámara, mano, colgar).",
     "permissions": ["office", "teams", "teams.chat"]},
]


@router.get("/api/store/builtin")
async def builtin():
    return {"apps": [{**b, "permissions": [PERMISSIONS[p] for p in b["permissions"]]} for b in BUILTIN]}


@router.get("/api/store/apps")
async def list_apps(q: str = ""):
    apps = latest_approved()
    q = q.strip().lower()[:60]
    if q:
        apps = [a for a in apps if q in (a["name"] + " " + a["description"] + " " + a["id"]).lower()]
    return {"apps": apps}


@router.get("/api/store/apps/{app_id}")
async def app_detail(app_id: str):
    app = next((a for a in latest_approved() if a["id"] == app_id), None)
    if not app:
        raise HTTPException(404, "No existe")
    return {**app, "sources": read_sources(app_id, app["version"]),
            "install_url": f"{config.BASE_URL}/store/zip/{app_id}/{app['version']}.zip"}


class Report(BaseModel):
    reason: str = Field(min_length=5, max_length=300)


@router.post("/api/store/apps/{app_id}/report", dependencies=[Depends(csrf)])
async def report(app_id: str, body: Report, u=Depends(current_user)):
    if not db.one("SELECT 1 FROM store_apps WHERE id=?", (app_id,)):
        raise HTTPException(404, "No existe")
    db.x("INSERT OR REPLACE INTO store_reports(app_id,user_id,reason,created_at) VALUES(?,?,?,?)",
         (app_id, u["id"], body.reason.strip(), int(time.time())))
    return {"ok": True}


# --- rutas de quien publica ---------------------------------------------------------------------------

@router.post("/api/me/apps", dependencies=[Depends(csrf)])
async def upload(request: Request, u=Depends(current_user)):
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_ZIP_BYTES:
        raise HTTPException(413, "El zip es demasiado grande (máximo 5 MB)")
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_ZIP_BYTES:
            raise HTTPException(413, "El zip es demasiado grande (máximo 5 MB)")
    try:
        return publish(u, data)
    except StoreError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/me/apps")
async def my_apps(u=Depends(current_user)):
    out = []
    for a in db.q("SELECT id, downloads FROM store_apps WHERE owner_id=? ORDER BY created_at", (u["id"],)):
        versions = db.q("SELECT * FROM store_versions WHERE app_id=?", (a["id"],))
        versions = sorted(versions, key=lambda v: vkey(v["version"]), reverse=True)
        out.append({"id": a["id"], "downloads": a["downloads"], "versions": [
            {"version": v["version"], "name": v["name"], "status": v["status"], "note": v["note"],
             "level": v["level"], "issues": json.loads(v["issues"]), "created_at": v["created_at"]} for v in versions]})
    return {"apps": out, "max": config.STORE_MAX_APPS}


@router.delete("/api/me/apps/{app_id}", dependencies=[Depends(csrf)])
async def delete_my_app(app_id: str, u=Depends(current_user)):
    if not db.one("SELECT 1 FROM store_apps WHERE id=? AND owner_id=?", (app_id, u["id"])):
        raise HTTPException(404, "No existe")
    db.x("DELETE FROM store_apps WHERE id=?", (app_id,))
    purge_files(app_id)
    return {"ok": True}


# --- administración -----------------------------------------------------------------------------------

@router.get("/api/admin/store")
async def admin_store(_=Depends(admin_user)):
    pending = []
    for v in db.q("SELECT v.*, u.display_name owner FROM store_versions v JOIN store_apps a ON a.id=v.app_id "
                  "JOIN users u ON u.id=a.owner_id WHERE v.status='pending' ORDER BY v.created_at"):
        pending.append({**_view(v, v["owner"]), "issues": json.loads(v["issues"]), "created_at": v["created_at"]})
    reports = [dict(r) for r in db.q(
        "SELECT r.app_id, r.reason, r.created_at, u.display_name who FROM store_reports r JOIN users u ON u.id=r.user_id "
        "ORDER BY r.created_at DESC LIMIT 100")]
    return {"pending": pending, "reports": reports, "published": latest_approved()}


@router.get("/api/admin/store/{app_id}/{version}/source")
async def admin_source(app_id: str, version: str, _=Depends(admin_user)):
    if not ID_RE.match(app_id) or not VERSION_RE.match(version):
        raise HTTPException(404, "No existe")
    return {"sources": read_sources(app_id, version)}


class Review(BaseModel):
    approve: bool
    note: str = Field(default="", max_length=300)


@router.post("/api/admin/store/{app_id}/{version}/review", dependencies=[Depends(csrf)])
async def admin_review(app_id: str, version: str, body: Review, _=Depends(admin_user)):
    row = db.one("SELECT status FROM store_versions WHERE app_id=? AND version=?", (app_id, version))
    if not row:
        raise HTTPException(404, "No existe")
    db.x("UPDATE store_versions SET status=?, note=?, reviewed_at=? WHERE app_id=? AND version=?",
         ("approved" if body.approve else "rejected", body.note.strip(), int(time.time()), app_id, version))
    return {"ok": True}


@router.delete("/api/admin/store/{app_id}", dependencies=[Depends(csrf)])
async def admin_remove(app_id: str, _=Depends(admin_user)):
    if not db.one("SELECT 1 FROM store_apps WHERE id=?", (app_id,)):
        raise HTTPException(404, "No existe")
    db.x("DELETE FROM store_apps WHERE id=?", (app_id,))
    purge_files(app_id)
    return {"ok": True}
