"""gunicorn entry point: hq_api.wsgi:application. Reads its settings from the container environment. The database password is
read from the environment once and handed to the driver; it is never logged, printed or put in a message."""
from __future__ import annotations

import os

from .app import Config, make_app
from .pg import PgStore
from .schema import load_collections

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_DIR = os.environ.get("HQ_CONFIG_DIR", "/app/config")


def _csv(name: str):
    v = os.environ.get(name, "").strip()
    return [x.strip() for x in v.split(",") if x.strip()] or None


store = PgStore(host=os.environ.get("CODYHQ_DB_HOST", "codyhq-postgres"), port=int(os.environ.get("CODYHQ_DB_PORT", "5432")),
                dbname=os.environ.get("CODYHQ_DB_NAME", "codyhq"), user="codyhq_api", password=os.environ["CODYHQ_API_DB_PASSWORD"])
application = make_app(
    store,
    load_collections(os.path.join(CONFIG_DIR, "notebooks")),     # a bad collection file stops the service here, loudly
    Config(homestead_file=os.path.join(CONFIG_DIR, "homestead.local.json"),
           homestead_example=os.path.join(CONFIG_DIR, "homestead.example.json"),
           trust_tailscale_headers=os.environ.get("HQ_TRUST_TAILSCALE_HEADERS") == "1",
           allowed_hosts=_csv("HQ_ALLOWED_HOSTS")))
