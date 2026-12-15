import io, json, os, tempfile, zipfile
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["ADMINS"] = "github:1"
from fastapi.testclient import TestClient
from app import auth, db, store
from app.main import app

H = {"X-Requested-With": "dash", "Content-Type": "application/zip"}
J = {"X-Requested-With": "dash"}


def login(subject, name="Ana"):
    uid = auth.upsert_user("github", subject, name, "")
    c = TestClient(app)
    c.cookies.set(auth.SESSION_COOKIE, auth.start_session(uid))
    return c, uid


def make_zip(app_id="saludo", version="1.0.0", main="from asistente.appkit import AppBase\nclass App(AppBase):\n    pass\n",
             extra=None, prefix="", manifest=None):
    m = {"id": app_id, "name": "Saludo", "version": version, "description": "Hola", "permissions": ["notify"]}
    m.update(manifest or {})
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(prefix + "app.json", json.dumps(m))
        z.writestr(prefix + "main.py", main)
        for k, v in (extra or {}).items():
            z.writestr(prefix + k, v)
    return out.getvalue()


def test_upload_review_and_index():
    with TestClient(app):
        user, _ = login("10")
        admin, _ = login("1", "Admin")
        anon = TestClient(app)
        assert anon.post("/api/me/apps", content=make_zip(), headers=H).status_code == 401
        assert user.post("/api/me/apps", content=make_zip(), headers={"Content-Type": "application/zip"}).status_code == 403  # csrf
        r = user.post("/api/me/apps", content=make_zip(prefix="saludo/"), headers=H)    # carpeta raíz admitida
        assert r.status_code == 200 and r.json()["status"] == "pending" and r.json()["level"] == "safe"
        assert anon.get("/store/index.json").json()["apps"] == []                      # aún no es pública
        assert anon.get("/store/zip/saludo/1.0.0.zip").status_code == 404
        assert user.get("/api/admin/store").status_code == 403
        pend = admin.get("/api/admin/store").json()["pending"]
        assert [p["id"] for p in pend] == ["saludo"]
        assert "main.py" in admin.get("/api/admin/store/saludo/1.0.0/source").json()["sources"]
        assert admin.post("/api/admin/store/saludo/1.0.0/review", json={"approve": True}, headers=J).status_code == 200
        entry = anon.get("/store/index.json").json()["apps"][0]
        assert entry["id"] == "saludo" and entry["repo"].endswith("/store/zip/saludo/1.0.0.zip") and entry["community"]
        blob = anon.get(entry["repo"].replace(store.config.BASE_URL, "")).content
        import hashlib
        assert hashlib.sha256(blob).hexdigest() == entry["sha256"]
        assert "main.py" in zipfile.ZipFile(io.BytesIO(blob)).namelist()
        assert anon.get("/api/store/apps?q=hola").json()["apps"][0]["publisher"] == "Ana"
        assert anon.get("/api/store/apps?q=zzz").json()["apps"] == []
        assert "main.py" in anon.get("/api/store/apps/saludo").json()["sources"]
        assert db.one("SELECT downloads FROM store_apps WHERE id='saludo'")["downloads"] == 1


def test_rules():
    with TestClient(app):
        a, _ = login("20")
        b, _ = login("21", "Beto")
        bad = lambda blob: a.post("/api/me/apps", content=blob, headers=H)
        assert bad(b"no es un zip").status_code == 422
        assert bad(make_zip(extra={"x.exe": "MZ"})).status_code == 422                  # ejecutable
        assert bad(make_zip(extra={"../x.py": "1"})).status_code == 422                 # ruta peligrosa
        assert bad(make_zip(app_id="translator")).status_code == 422                    # reservado
        assert bad(make_zip(main="def (:")).status_code == 422                          # sintaxis
        assert bad(make_zip(manifest={"permissions": ["root"]})).status_code == 422
        assert bad(make_zip(manifest={"permissions": ["network"]})).status_code == 422  # network sin dominios
        assert bad(make_zip(version="x")).status_code == 422
        r = bad(make_zip(app_id="peligro", main="import os\nos.system('x')\n"))
        assert r.status_code == 200 and r.json()["level"] == "advanced" and r.json()["issues"]
        assert bad(make_zip(app_id="peligro")).status_code == 200                       # misma versión pendiente: se reemplaza
        assert b.post("/api/me/apps", content=make_zip(app_id="peligro", version="2.0.0"), headers=H).status_code == 422   # id ajeno
        assert len(a.get("/api/me/apps").json()["apps"]) == 1
        assert a.delete("/api/me/apps/peligro", headers=J).status_code == 200
        assert a.get("/api/me/apps").json()["apps"] == []


def test_admin_publishes_directly_versions_and_reports():
    with TestClient(app):
        admin, _ = login("1", "Admin")
        u, uid = login("30", "Cris")
        assert admin.post("/api/me/apps", content=make_zip(app_id="reloj"), headers=H).json()["status"] == "approved"
        assert admin.post("/api/me/apps", content=make_zip(app_id="reloj"), headers=H).status_code == 422   # versión ya publicada
        assert admin.post("/api/me/apps", content=make_zip(app_id="reloj", version="1.10.0"), headers=H).status_code == 200
        assert admin.post("/api/me/apps", content=make_zip(app_id="reloj", version="1.9.0"), headers=H).status_code == 200
        assert TestClient(app).get("/api/store/apps/reloj").json()["version"] == "1.10.0"   # orden numérico, no de texto
        assert u.post("/api/store/apps/reloj/report", json={"reason": "huele raro"}, headers=J).status_code == 200
        assert admin.get("/api/admin/store").json()["reports"][0]["app_id"] == "reloj"
        assert u.post("/api/me/apps", content=make_zip(app_id="cris"), headers=H).status_code == 200
        assert store.zip_path("cris", "1.0.0").is_file()
        assert u.delete("/api/me", headers=J).status_code == 200                      # borrar la cuenta borra sus APPs
        assert not store.zip_path("cris", "1.0.0").exists()
        assert db.one("SELECT 1 FROM store_apps WHERE id='cris'") is None
        assert admin.delete("/api/admin/store/reloj", headers=J).status_code == 200
        assert TestClient(app).get("/api/store/apps/reloj").status_code == 404


def test_apps_page():
    with TestClient(app) as c:
        r = c.get("/apps")
        assert r.status_code == 200 and "{{" not in r.text
