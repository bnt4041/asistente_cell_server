import os, tempfile, time
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["ADMINS"] = "github:1"
from fastapi.testclient import TestClient
from app import auth, creds, db, usage
from app.main import app

H = {"X-Requested-With": "dash"}


def login(subject="1", provider="github"):
    uid = auth.upsert_user(provider, subject, "Ana", "")
    c = TestClient(app)
    c.cookies.set(auth.SESSION_COOKIE, auth.start_session(uid))
    return c, uid


def test_pages_and_headers():
    with TestClient(app) as c:
        for p in ["/", "/descargas", "/acceso", "/cuenta", "/privacidad", "/aviso-legal"]:
            r = c.get(p)
            assert r.status_code == 200 and "{{" not in r.text, p
        assert "default-src 'none'" in c.get("/").headers["content-security-policy"]
        assert c.get("/api/me").status_code == 401
        assert c.get("/auth/github/login").status_code == 404   # sin secretos configurados


def test_csrf_and_credentials():
    with TestClient(app):
        c, uid = login("2")
        assert c.post("/api/me/credentials", json={"name": "pc"}).status_code == 403   # sin cabecera
        r = c.post("/api/me/credentials", json={"name": "pc"}, headers=H)
        key = r.json()["key"]
        assert creds.lookup(key)["user_id"] == uid
        assert db.one("SELECT key_hash FROM credentials WHERE id=?", (r.json()["id"],))["key_hash"] != key
        assert c.delete("/api/me/credentials/" + r.json()["id"], headers=H).status_code == 200
        assert creds.lookup(key) is None                                              # revocada


def test_quota_and_limit():
    with TestClient(app):
        c, uid = login("3")
        for i in range(5):
            assert c.post("/api/me/credentials", json={"name": f"k{i}"}, headers=H).status_code == 200
        assert c.post("/api/me/credentials", json={"name": "x"}, headers=H).status_code == 409
        cid = usage.user_cred_ids(uid)[0]
        assert not usage.over_quota(uid)
        usage.add(cid, bytes=usage.quota_for(uid) + 1)
        assert usage.over_quota(uid)


def test_admin_only_and_delete():
    with TestClient(app):
        user, uid = login("4")
        assert user.get("/api/admin/summary").status_code == 403
        admin, _ = login("1")
        assert admin.get("/api/admin/summary").json()["users"] >= 2
        user.post("/api/me/credentials", json={"name": "a"}, headers=H)
        assert user.delete("/api/me", headers=H).status_code == 200
        assert db.one("SELECT 1 FROM users WHERE id=?", (uid,)) is None
        assert db.one("SELECT 1 FROM credentials WHERE user_id=?", (uid,)) is None
