"""Páginas HTML: un layout común y fragmentos en web/pages/. Sin plantillas externas."""
import html
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, PlainTextResponse

from . import config

WEB = Path(__file__).resolve().parent.parent / "web"
router = APIRouter()

PAGES = {  # ruta -> (fichero, título, script)
    "/": ("home", "Tu PC, en tu bolsillo", "home"),
    "/descargas": ("descargas", "Descargas", "descargas"),
    "/apps": ("apps", "APPs de la comunidad", "apps"),
    "/acceso": ("acceso", "Acceder", "acceso"),
    "/cuenta": ("cuenta", "Mi cuenta", "cuenta"),
    "/admin": ("admin", "Administración", "admin"),
    "/privacidad": ("privacidad", "Política de privacidad", ""),
    "/aviso-legal": ("aviso-legal", "Aviso legal y descargo de responsabilidad", ""),
}
NOINDEX = {"/acceso", "/cuenta", "/admin"}


def vars_() -> dict:
    pending = lambda v: html.escape(v) if v else "<mark>[pendiente de completar]</mark>"
    return {
        "LEGAL_NAME": pending(config.LEGAL_NAME), "LEGAL_ID": pending(config.LEGAL_ID),
        "LEGAL_ADDRESS": pending(config.LEGAL_ADDRESS), "CONTACT_EMAIL": pending(config.CONTACT_EMAIL),
        "BASE_URL": html.escape(config.BASE_URL),
        "DOMAIN": html.escape(config.BASE_URL.split("://", 1)[-1]),
        "QUOTA_GB": f"{config.DAILY_BYTES_QUOTA / 1024**3:g}",
        "MAX_CREDENTIALS": str(config.MAX_CREDENTIALS),
        "STORE_MAX_APPS": str(config.STORE_MAX_APPS),
    }


def static_version() -> str:
    """Versión de los estáticos (mtime más reciente): cambia al desplegar y evita el CSS/JS en caché."""
    try:
        return str(int(max(f.stat().st_mtime for f in (WEB / "static").iterdir())))
    except (OSError, ValueError):
        return "0"


def render(route: str) -> str:
    name, title, script = PAGES[route]
    body = (WEB / "pages" / f"{name}.html").read_text(encoding="utf-8")
    layout = (WEB / "layout.html").read_text(encoding="utf-8")
    v = static_version()
    scripts = f'<script src="/static/site.js?v={v}" defer></script>'
    if route == "/cuenta":
        scripts += f'<script src="/static/qrcode.js?v={v}" defer></script>'
    if script:
        scripts += f'<script src="/static/{script}.js?v={v}" defer></script>'
    robots = '<meta name="robots" content="noindex">' if route in NOINDEX else ""
    layout = layout.replace("/static/app.css", f"/static/app.css?v={v}")
    out = layout.replace("{{TITLE}}", html.escape(title)).replace("{{ROBOTS}}", robots) \
                .replace("{{SCRIPTS}}", scripts).replace("{{BODY}}", body)
    for k, v in vars_().items():
        out = out.replace("{{" + k + "}}", v)
    return out


def make(route: str):
    async def handler():
        return HTMLResponse(render(route), headers={"Cache-Control": "no-cache"})
    return handler


for _r in PAGES:
    router.add_api_route(_r, make(_r), methods=["GET"], include_in_schema=False)


@router.get("/robots.txt", include_in_schema=False)
async def robots():
    return PlainTextResponse("User-agent: *\nDisallow: /cuenta\nDisallow: /admin\nDisallow: /api/\nDisallow: /auth/\n")
