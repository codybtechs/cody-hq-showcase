#!/usr/bin/env python3
"""The real API app over an in-memory store, for the browser tests only (never shipped: the image runs gunicorn on wsgi.py).
   python3 -I -B tests/api/dev_server.py [port]      prints "READY <port>" when it is listening.
Synthetic data only; nothing is persisted. `GET /__test/outage` flips the store to failing, `/__test/recover` back, `/__test/reset` empties it."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))    # python -I leaves the script directory off the path

from wsgiref.simple_server import WSGIRequestHandler, make_server

from _h import ROOT, collections
from hq_api.app import Config, make_app
from hq_api.store import MemoryStore

store = MemoryStore()
app = make_app(store, collections(), Config(log=lambda e: None, read_per_min=100000, write_per_min=100000,
                                            homestead_example=os.path.join(ROOT, "config", "homestead.example.json")))


def wrapper(environ, start_response):
    if environ.get("PATH_INFO", "").startswith("/__test/"):
        path = environ["PATH_INFO"]
        store.fail = path.endswith("outage")
        if path.endswith("reset"):
            store.rows.clear()
            store.audit.clear()
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"ok"]
    return app(environ, start_response)


class Quiet(WSGIRequestHandler):
    def log_message(self, *a):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    srv = make_server("127.0.0.1", port, wrapper, handler_class=Quiet)
    print("READY %d" % srv.server_address[1], flush=True)
    srv.serve_forever()
