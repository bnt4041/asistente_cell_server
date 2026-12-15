import sqlite3
import threading
from pathlib import Path

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY,
  display_name TEXT NOT NULL,
  avatar_url TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT 'user',
  banned INTEGER NOT NULL DEFAULT 0,
  quota_bytes INTEGER,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS identities(
  provider TEXT NOT NULL, subject TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  PRIMARY KEY(provider, subject)
);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_states(
  state_hash TEXT PRIMARY KEY, provider TEXT NOT NULL,
  verifier TEXT NOT NULL, expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS credentials(
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL, last_seen INTEGER, revoked_at INTEGER
);
CREATE TABLE IF NOT EXISTS usage_daily(
  cred_id TEXT NOT NULL, day TEXT NOT NULL,
  bytes INTEGER NOT NULL DEFAULT 0, ws_sessions INTEGER NOT NULL DEFAULT 0,
  http_requests INTEGER NOT NULL DEFAULT 0, seconds INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(cred_id, day)
);
CREATE TABLE IF NOT EXISTS downloads(
  kind TEXT NOT NULL, day TEXT NOT NULL, count INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(kind, day)
);
CREATE TABLE IF NOT EXISTS store_apps(
  id TEXT PRIMARY KEY,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at INTEGER NOT NULL, downloads INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS store_versions(
  app_id TEXT NOT NULL REFERENCES store_apps(id) ON DELETE CASCADE,
  version TEXT NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  author TEXT NOT NULL DEFAULT '', icon TEXT NOT NULL DEFAULT '', homepage TEXT NOT NULL DEFAULT '',
  permissions TEXT NOT NULL DEFAULT '[]', network TEXT NOT NULL DEFAULT '[]',
  level TEXT NOT NULL DEFAULT 'safe', issues TEXT NOT NULL DEFAULT '[]',
  sha256 TEXT NOT NULL, size INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', note TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL, reviewed_at INTEGER,
  PRIMARY KEY(app_id, version)
);
CREATE TABLE IF NOT EXISTS store_reports(
  app_id TEXT NOT NULL REFERENCES store_apps(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  reason TEXT NOT NULL, created_at INTEGER NOT NULL,
  PRIMARY KEY(app_id, user_id)
);
"""

_conn_path: Path | None = None


def init(path: Path) -> None:
    global _conn
    path.parent.mkdir(parents=True, exist_ok=True)
    _conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.execute("PRAGMA foreign_keys=ON")
    _conn.executescript(SCHEMA)
    for col in ("key_enc",):       # datos de vinculación que registra el PC
        try:
            _conn.execute(f"ALTER TABLE credentials ADD COLUMN {col} TEXT")
        except Exception:
            pass


def q(sql: str, args: tuple = ()) -> list[sqlite3.Row]:
    with _lock:
        return _conn.execute(sql, args).fetchall()


def one(sql: str, args: tuple = ()):
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql: str, args: tuple = ()) -> int:
    with _lock:
        return _conn.execute(sql, args).lastrowid
