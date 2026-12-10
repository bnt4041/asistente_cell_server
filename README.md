# Dash

Plataforma web y relé para el [Asistente IA](https://github.com/bnt4041/asistente_incell): conecta el PC con el móvil a través de HTTPS sin abrir puertos, con acceso por GitHub/Google, claves revocables, control de uso, descargas desde GitHub Releases y textos legales.

Despliegue de referencia: <https://dash.pirueta.online>.

## Estructura
- `app/` — backend FastAPI: relé (`relay.py`), acceso OAuth (`auth.py`), cuenta y administración (`api.py`), descargas (`downloads.py`), páginas (`pages.py`).
- `web/` — frontend sin build (HTML + JS + CSS), con CSP estricta.
- `tests/` — `pytest`.

## Puesta en marcha
```bash
cp .env.example .env      # rellena OAuth, repos y datos legales
docker compose up -d --build
```
`docker-compose.yml` asume Traefik con la red externa `traefik_proxy` y el resolvedor `letsencrypt`; adáptalo a tu proxy. Los datos (SQLite y `keys.txt`) viven en `./data`.

Callbacks OAuth: `<BASE_URL>/auth/github/callback` y `<BASE_URL>/auth/google/callback`.

## Modo autónomo
Sin cuentas: pon una clave por línea (32+ caracteres) en `data/keys.txt`. Valen para el PC y el móvil, sin límites de cuota.

## Protocolo del relé
Descrito al principio de `app/relay.py`.

## Desarrollo
```bash
pip install -r requirements.txt pytest
python -m pytest -q tests
```

## Créditos
Tipografía [Manrope](https://fonts.google.com/specimen/Manrope) (SIL OFL 1.1), incluida en `web/static/`.
