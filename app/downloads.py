"""Descargas: último release de GitHub (caché de 10 min) y, si no hay, los ficheros alojados en data/files
(con manifest.json: {"desktop": {"file": ..., "version": ...}, "apk": {...}})."""
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, RedirectResponse

from . import config, db, usage

router = APIRouter()
_cache: dict[str, tuple[float, dict | None]] = {}
TTL = 600
DESKTOP_EXT = (".exe", ".msi", ".zip")


async def latest(repo: str) -> dict | None:
    if not repo:
        return None
    hit = _cache.get(repo)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    data = hit[1] if hit else None
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"https://api.github.com/repos/{repo}/releases/latest",
                            headers={"Accept": "application/vnd.github+json"})
        data = r.json() if r.status_code == 200 else None
    except Exception:
        pass                         # se conserva la caché anterior si GitHub no responde
    _cache[repo] = (time.time(), data)
    return data


def pick(release: dict | None, kind: str) -> dict | None:
    if not release:
        return None
    assets = release.get("assets") or []
    if kind == "apk":
        c = [a for a in assets if a["name"].lower().endswith(".apk")]
    else:
        c = sorted((a for a in assets if a["name"].lower().endswith(DESKTOP_EXT)),
                   key=lambda a: DESKTOP_EXT.index(a["name"].lower()[a["name"].rfind("."):]))
    if not c:
        return None
    a = c[0]
    digest = a.get("digest") or ""
    return {"name": a["name"], "size": a.get("size", 0),
            "sha256": digest.split(":", 1)[1] if digest.startswith("sha256:") else "",
            "version": release.get("tag_name", ""), "published": release.get("published_at", ""),
            "release_url": release.get("html_url", ""), "url": a["browser_download_url"]}


FILES = Path(config.DATA_DIR) / "files" if hasattr(config, "DATA_DIR") else Path("/data/files")
_sha: dict[tuple[str, float], str] = {}


def local(kind: str) -> dict | None:
    try:
        m = json.loads((FILES / "manifest.json").read_text())[kind]
        f = (FILES / m["file"]).resolve()
        if f.parent != FILES.resolve() or not f.is_file():
            return None
        st = f.stat()
        key = (f.name, st.st_mtime)
        if key not in _sha:
            h = hashlib.sha256()
            with f.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            _sha[key] = h.hexdigest()
        return {"name": f.name, "size": st.st_size, "sha256": _sha[key], "version": m.get("version", ""),
                "published": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(),
                "release_url": "", "url": "", "path": str(f)}
    except Exception:
        return None


async def info(kind: str) -> dict | None:
    repo = config.REPO_APK if kind == "apk" else config.REPO_DESKTOP
    return pick(await latest(repo), kind) or local(kind)


@router.get("/api/downloads")
async def downloads():
    out = {}
    for kind in ("desktop", "apk"):
        i = await info(kind)
        out[kind] = {k: v for k, v in i.items() if k not in ("url", "path")} if i else None
    out["configured"] = bool(config.REPO_DESKTOP or config.REPO_APK)
    return out


@router.get("/get/{kind}")
async def get(kind: str):
    if kind not in ("desktop", "apk", "portable"):
        raise HTTPException(404)
    i = local(kind) if kind == "portable" else await info(kind)
    repo = config.REPO_APK if kind == "apk" else config.REPO_DESKTOP
    if not i or not (i.get("path") or i["url"].startswith(f"https://github.com/{repo}/")):
        raise HTTPException(404, "Descarga no disponible")
    db.x("INSERT INTO downloads(kind,day,count) VALUES(?,?,1) "
         "ON CONFLICT(kind,day) DO UPDATE SET count=count+1", (kind, usage.today()))
    if i.get("path"):
        return FileResponse(i["path"], filename=i["name"])
    return RedirectResponse(i["url"], status_code=302)
