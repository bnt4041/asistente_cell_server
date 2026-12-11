import os
from pathlib import Path


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except ValueError:
        return default


BASE_URL = env("BASE_URL", "https://dash.pirueta.online").rstrip("/")
DATA_DIR = Path(env("DATA_DIR", "/data"))
DB_PATH = DATA_DIR / "dash.db"
SECRET_FILE = DATA_DIR / "secret.key"       # clave de cifrado de las claves de las cuentas (se crea sola)
KEYS_FILE = DATA_DIR / "keys.txt"          # claves autónomas (modo fase 0), una por línea

GITHUB_CLIENT_ID = env("GITHUB_CLIENT_ID")
GITHUB_CLIENT_SECRET = env("GITHUB_CLIENT_SECRET")
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET")

# «github:12345,google:1098…»: quienes tienen rol admin al iniciar sesión
ADMINS = {x.strip() for x in env("ADMINS").split(",") if x.strip()}

# Repos de GitHub (owner/repo) de los que salen las descargas
REPO_DESKTOP = env("REPO_DESKTOP")
REPO_APK = env("REPO_APK") or REPO_DESKTOP

# Límites de uso
DAILY_BYTES_QUOTA = env_int("DAILY_BYTES_QUOTA", 2 * 1024**3)   # por cuenta y día (UTC)
MAX_CREDENTIALS = env_int("MAX_CREDENTIALS", 5)

# Datos del responsable (textos legales)
LEGAL_NAME = env("LEGAL_NAME")
LEGAL_ID = env("LEGAL_ID")
LEGAL_ADDRESS = env("LEGAL_ADDRESS")
CONTACT_EMAIL = env("CONTACT_EMAIL")

SECURE_COOKIE = BASE_URL.startswith("https://")
