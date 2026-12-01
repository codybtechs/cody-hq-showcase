"""Shared helpers for the API tests: put api/ on the path and call the WSGI app directly. Synthetic data only."""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "api"))

from hq_api.app import Config, make_app          # noqa: E402
from hq_api.schema import load_collections       # noqa: E402
from hq_api.store import MemoryStore             # noqa: E402

HOST = "100.64.0.9:5680"
GOOD = {"HTTP_HOST": HOST, "HTTP_ORIGIN": "http://" + HOST, "HTTP_X_HQ_CLIENT": "web"}


def collections():
    return load_collections(os.path.join(ROOT, "config", "notebooks"))


def new_app(**cfg):
    logs = []
    store = MemoryStore()
    conf = Config(log=logs.append, homestead_file=cfg.pop("homestead_file", ""), homestead_example=cfg.pop("homestead_example", ""), **cfg)
    return make_app(store, collections(), conf), store, logs


def call(app, method, path, body=None, headers=None, query="", raw=None, ctype="application/json", host_headers=True):
    """-> (status int, parsed json or None, response headers dict)."""
    data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else b"")
    env = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query, "REMOTE_ADDR": "100.64.0.20", "SERVER_NAME": "x",
           "SERVER_PORT": "80", "wsgi.input": io.BytesIO(data), "wsgi.url_scheme": "http"}
    if method in ("POST", "PATCH", "PUT", "DELETE") or data:
        env["CONTENT_LENGTH"] = str(len(data))
        if ctype:
            env["CONTENT_TYPE"] = ctype
    if host_headers:
        env.update({"HTTP_HOST": HOST})
    env.update(headers or {})
    out = {}

    def start(status, hdrs):
        out["status"] = int(status.split(" ", 1)[0])
        out["headers"] = {k: v for k, v in hdrs}
    chunks = app(env, start)
    raw_out = b"".join(chunks)
    try:
        parsed = json.loads(raw_out.decode("utf-8")) if raw_out else None
    except ValueError:
        parsed = None
    return out["status"], parsed, out["headers"]


def sit(**over):
    d = {"date": "2030-11-03", "start_time": "06:10", "end_time": "09:40", "stand": "Ridge stand", "wind_dir": "NW", "wind_mph": 8,
         "temp_f": 31, "sightings": [{"species": "doe", "count": 2, "notes": "moving along the creek"}], "shot_taken": False,
         "notes": "synthetic frosty morning"}
    d.update(over)
    return d
