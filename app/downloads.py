"""Descargas desde GitHub Releases (último release de cada repo), con caché de 10 min.
La web solo enlaza a GitHub; no aloja los binarios."""
import time

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import RedirectResponse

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


async def info(kind: str) -> dict | None:
    repo = config.REPO_APK if kind == "apk" else config.REPO_DESKTOP
    return pick(await latest(repo), kind)


@router.get("/api/downloads")
async def downloads():
    out = {}
    for kind in ("desktop", "apk"):
        i = await info(kind)
        out[kind] = {k: v for k, v in i.items() if k != "url"} if i else None
    out["configured"] = bool(config.REPO_DESKTOP or config.REPO_APK)
    return out


@router.get("/get/{kind}")
async def get(kind: str):
    if kind not in ("desktop", "apk"):
        raise HTTPException(404)
    i = await info(kind)
    repo = config.REPO_APK if kind == "apk" else config.REPO_DESKTOP
    if not i or not i["url"].startswith(f"https://github.com/{repo}/"):
        raise HTTPException(404, "Descarga no disponible")
    db.x("INSERT INTO downloads(kind,day,count) VALUES(?,?,1) "
         "ON CONFLICT(kind,day) DO UPDATE SET count=count+1", (kind, usage.today()))
    return RedirectResponse(i["url"], status_code=302)
