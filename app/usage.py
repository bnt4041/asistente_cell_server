"""Contadores de uso: en memoria y volcados a SQLite cada pocos segundos.
Solo cifras agregadas por credencial y día; sin direcciones IP ni contenido."""
import time

from . import config, db

pending: dict[str, dict[str, int]] = {}


def today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def add(cred_id: str, bytes: int = 0, ws: int = 0, http: int = 0, seconds: int = 0) -> None:
    p = pending.setdefault(cred_id, {"bytes": 0, "ws": 0, "http": 0, "seconds": 0})
    p["bytes"] += bytes
    p["ws"] += ws
    p["http"] += http
    p["seconds"] += seconds


def flush() -> None:
    global pending
    snap, pending = pending, {}
    day = today()
    for cid, p in snap.items():
        db.x(
            "INSERT INTO usage_daily(cred_id,day,bytes,ws_sessions,http_requests,seconds) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(cred_id,day) DO UPDATE SET bytes=bytes+excluded.bytes, "
            "ws_sessions=ws_sessions+excluded.ws_sessions, http_requests=http_requests+excluded.http_requests, "
            "seconds=seconds+excluded.seconds",
            (cid, day, p["bytes"], p["ws"], p["http"], p["seconds"]),
        )


def user_cred_ids(user_id: int) -> list[str]:
    return [r["id"] for r in db.q("SELECT id FROM credentials WHERE user_id=?", (user_id,))]


def user_bytes_today(user_id: int) -> int:
    ids = user_cred_ids(user_id)
    if not ids:
        return 0
    marks = ",".join("?" * len(ids))
    row = db.one(f"SELECT COALESCE(SUM(bytes),0) s FROM usage_daily WHERE day=? AND cred_id IN ({marks})",
                 (today(), *ids))
    return int(row["s"]) + sum(pending.get(i, {}).get("bytes", 0) for i in ids)


def quota_for(user_id: int) -> int:
    row = db.one("SELECT quota_bytes FROM users WHERE id=?", (user_id,))
    if row and row["quota_bytes"] is not None:
        return int(row["quota_bytes"])
    return config.DAILY_BYTES_QUOTA


def over_quota(user_id: int | None) -> bool:
    if user_id is None:          # claves de fichero (autoalojado): sin límite
        return False
    q = quota_for(user_id)
    return q > 0 and user_bytes_today(user_id) >= q
