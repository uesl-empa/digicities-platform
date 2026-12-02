# SPDX-License-Identifier: Apache-2.0
# Copyright © 2026, Empa, James Allan, Reto Fricker

"""In-process stand-ins for the two HTTP services the user's path needs.

``FakeTriplestore`` speaks the part of the Fuseki protocol the platform and the
agent use (dataset admin, SPARQL query and update, Graph Store), over an
in-memory Oxigraph store per dataset name. Every caller reaches it over real
HTTP, so no client, provisioning call or agent tool is patched. Oxigraph and
not rdflib: an rdflib dataset does not follow SPARQL where the platform relies
on it (its ``CLEAR DEFAULT`` empties the named graphs too).

``StubService`` is a model service: it answers a POST with a result and keeps
what it was sent.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import pyoxigraph as ox

WS_ID = "e2e-workspace"
B = f"/api/workspaces/{WS_ID}"

_RDF_FORMATS = {
    "text/turtle": ox.RdfFormat.TURTLE,
    "application/x-turtle": ox.RdfFormat.TURTLE,
    "application/n-triples": ox.RdfFormat.N_TRIPLES,
    "application/rdf+xml": ox.RdfFormat.RDF_XML,
}


class _Server:
    """A threaded HTTP server on a free local port, stopped with ``close()``."""

    def __init__(self, handler):
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


class FakeTriplestore(_Server):
    def __init__(self):
        self.datasets: dict[str, ox.Store] = {}
        self.lock = threading.RLock()
        store = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):          # keep test output quiet
                pass

            def _send(self, code: int, body: bytes = b"", ctype: str = "text/plain"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _body(self) -> bytes:
                n = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(n) if n else b""

            def _handle(self):
                try:
                    with store.lock:
                        code, body, ctype = store.handle(
                            self.command, self.path,
                            (self.headers.get("Content-Type") or "").split(";")[0].strip().lower(),
                            self._body())
                except Exception as exc:        # a bad query is the caller's 400
                    code, body, ctype = 400, f"{type(exc).__name__}: {exc}".encode(), "text/plain"
                self._send(code, body, ctype)

            do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = _handle

        super().__init__(Handler)

    # ── protocol ────────────────────────────────────────────────────────────
    def handle(self, method: str, raw_path: str, ctype: str, body: bytes):
        parts = urlsplit(raw_path)
        qs = parse_qs(parts.query, keep_blank_values=True)
        segs = [unquote(s) for s in parts.path.strip("/").split("/") if s]
        if segs and segs[0] == "$":
            return self._admin(method, segs[1:], ctype, body)
        if len(segs) < 2 or segs[0] not in self.datasets:
            return 404, b"no such dataset", "text/plain"
        ds, service = self.datasets[segs[0]], segs[1]
        form = parse_qs(body.decode("utf-8"), keep_blank_values=True) \
            if ctype == "application/x-www-form-urlencoded" else {}
        if service in ("query", "sparql"):
            query = (qs.get("query") or form.get("query") or [body.decode("utf-8")])[0]
            return self._query(ds, query)
        if service == "update":
            update = (form.get("update") or qs.get("update") or [body.decode("utf-8")])[0]
            ds.update(update)
            return 200, b"", "text/plain"
        if service == "data":
            return self._graph_store(ds, method, qs, ctype, body)
        return 404, b"no such service", "text/plain"

    def _admin(self, method, segs, ctype, body):
        if segs[:1] == ["ping"] or segs[:1] == ["server"]:
            return 200, b"{}", "application/json"
        if segs[:1] != ["datasets"]:
            return 404, b"", "text/plain"
        if len(segs) == 1:
            if method == "POST":
                name = (parse_qs(body.decode("utf-8")).get("dbName") or [""])[0].strip("/")
                if not name:
                    return 400, b"dbName missing", "text/plain"
                self.datasets.setdefault(name, ox.Store())
                return 200, b"", "text/plain"
            listing = {"datasets": [{"ds.name": f"/{n}"} for n in sorted(self.datasets)]}
            return 200, json.dumps(listing).encode(), "application/json"
        name = segs[1]
        if method == "DELETE":
            self.datasets.pop(name, None)
            return 200, b"", "text/plain"
        if name in self.datasets:
            return 200, json.dumps({"ds.name": f"/{name}"}).encode(), "application/json"
        return 404, b"", "text/plain"

    @staticmethod
    def _query(ds: ox.Store, query: str):
        res = ds.query(query)
        if isinstance(res, ox.QueryTriples):
            return 200, res.serialize(format=ox.RdfFormat.TURTLE), "text/turtle"
        return (200, res.serialize(format=ox.QueryResultsFormat.JSON),
                "application/sparql-results+json")

    @staticmethod
    def _graph_store(ds: ox.Store, method, qs, ctype, body):
        iri = (qs.get("graph") or [None])[0]
        graph = ox.NamedNode(iri) if iri else ox.DefaultGraph()
        if method in ("GET", "HEAD"):
            triples = (q.triple for q in ds.quads_for_pattern(None, None, None, graph))
            return 200, ox.serialize(triples, format=ox.RdfFormat.TURTLE), "text/turtle"
        if method == "DELETE":
            ds.remove_graph(graph) if iri else ds.update("CLEAR DEFAULT")
            return 204, b"", "text/plain"
        if method in ("PUT", "POST"):
            fmt = _RDF_FORMATS.get(ctype, ox.RdfFormat.TURTLE)
            parsed = list(ox.parse(body, format=fmt))          # all or nothing
            if method == "PUT":
                ds.update(f"CLEAR SILENT GRAPH <{iri}>" if iri else "CLEAR DEFAULT")
            ds.extend(ox.Quad(t.subject, t.predicate, t.object, graph) for t in parsed)
            return 200, b"", "text/plain"
        return 405, b"", "text/plain"

    # ── for assertions ──────────────────────────────────────────────────────
    def graph_sizes(self, dataset: str) -> dict[str, int]:
        """Triples per named graph of ``dataset`` (empty graphs left out)."""
        with self.lock:
            ds = self.datasets.get(dataset)
            if ds is None:
                return {}
            sizes: dict[str, int] = {}
            for quad in ds.quads_for_pattern(None, None, None, None):
                if isinstance(quad.graph_name, ox.NamedNode):
                    sizes[quad.graph_name.value] = sizes.get(quad.graph_name.value, 0) + 1
            return sizes


class StubService(_Server):
    """A model service. POST: keeps the payload, answers ``reply``. GET: 200."""

    def __init__(self, reply: dict | None = None):
        self.received: list[dict] = []
        self.reply = reply if reply is not None else {"status": "success", "total_cost": 1234.5}
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code: int, obj: dict):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def do_GET(self):
                self._send(200, {"status": "ok"})

            do_HEAD = do_GET

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    stub.received.append(json.loads(self.rfile.read(n) or b"{}"))
                except ValueError:
                    return self._send(400, {"error": "body is not JSON"})
                self._send(200, stub.reply)

        super().__init__(Handler)
