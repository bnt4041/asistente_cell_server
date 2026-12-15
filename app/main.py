import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import api, auth, config, db, downloads, pages, relay, store, usage

CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; style-src-attr 'unsafe-inline'; font-src 'self'; connect-src 'self'; "
       "img-src 'self' data: https://avatars.githubusercontent.com https://lh3.googleusercontent.com; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class SecurityHeaders:
    """Cabeceras de seguridad en todas las respuestas HTTP (ASGI puro: no afecta a los WebSocket)."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def wrapped(msg):
            if msg["type"] == "http.response.start":
                h = msg.setdefault("headers", [])
                names = {k.lower() for k, _ in h}
                extra = {b"content-security-policy": CSP.encode(), b"x-content-type-options": b"nosniff",
                         b"referrer-policy": b"same-origin", b"x-frame-options": b"DENY",
                         b"strict-transport-security": b"max-age=31536000",
                         b"permissions-policy": b"camera=(), microphone=(), geolocation=()"}
                h.extend((k, v) for k, v in extra.items() if k not in names)
            await send(msg)
        await self.app(scope, receive, wrapped)


@asynccontextmanager
async def lifespan(_):
    db.init(config.DB_PATH)
    task = asyncio.create_task(relay.maintenance())
    yield
    task.cancel()
    usage.flush()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(SecurityHeaders)
app.include_router(relay.router)
app.include_router(auth.router)
app.include_router(api.router)
app.include_router(downloads.router)
app.include_router(store.router)
app.include_router(pages.router)
app.mount("/static", StaticFiles(directory=Path(__file__).resolve().parent.parent / "web" / "static"), name="static")
