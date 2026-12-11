"""Credenciales del relé: de la base de datos (cuentas) o del fichero keys.txt (modo autónomo)."""
import hashlib
import hmac
import os
import secrets
import time

from . import config, db


def sha(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


_file = {"mtime": 0.0, "hashes": set()}


def _file_has(h: str) -> bool:
    try:
        m = config.KEYS_FILE.stat().st_mtime
        if m != _file["mtime"]:
            lines = [l.strip() for l in config.KEYS_FILE.read_text().splitlines()]
            _file["hashes"] = {sha(l) for l in lines if len(l) >= 32 and not l.startswith("#")}
            _file["mtime"] = m
    except OSError:
        _file["hashes"] = set()
    return any(hmac.compare_digest(h, k) for k in _file["hashes"])


def lookup(key: str) -> dict | None:
    """-> {'id', 'user_id'} o None. user_id None = clave de fichero."""
    h = sha(key)
    r = db.one(
        "SELECT c.id, c.user_id FROM credentials c JOIN users u ON u.id=c.user_id "
        "WHERE c.key_hash=? AND c.revoked_at IS NULL AND u.banned=0", (h,))
    if r:
        return {"id": r["id"], "user_id": r["user_id"]}
    if _file_has(h):
        return {"id": h[:24], "user_id": None}
    return None


def _fernet():
    from cryptography.fernet import Fernet
    if not config.SECRET_FILE.exists():
        config.SECRET_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(config.SECRET_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    return Fernet(config.SECRET_FILE.read_bytes())


def create(user_id: int, name: str) -> tuple[str, str]:
    key = secrets.token_urlsafe(32)
    h = sha(key)
    # La clave se guarda cifrada para poder volver a mostrarla (y su QR) en la zona personal; para autenticar se usa el hash.
    db.x("INSERT INTO credentials(id,user_id,name,key_hash,key_enc,created_at) VALUES(?,?,?,?,?,?)",
         (h[:24], user_id, name, h, _fernet().encrypt(key.encode()).decode(), int(time.time())))
    return h[:24], key


def reveal(cred_id: str, user_id: int) -> str | None:
    r = db.one("SELECT key_enc FROM credentials WHERE id=? AND user_id=? AND revoked_at IS NULL", (cred_id, user_id))
    if not r or not r["key_enc"]:
        return None
    try:
        return _fernet().decrypt(r["key_enc"].encode()).decode()
    except Exception:
        return None


def touch(cred_id: str) -> None:
    db.x("UPDATE credentials SET last_seen=? WHERE id=?", (int(time.time()), cred_id))
