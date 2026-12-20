"""Petite API HTTP du Pi pour la montre : enregistrement de son jeton APNs.

Route (jeton `REMOTE_API_TOKEN` du .env en `Authorization: Bearer <jeton>` ;
vide = accès ouvert, comme le WebSocket en test local) :
    POST /push/register {"token": hex}  jeton APNs de la montre (push_apns.py)

Les notifications elles-mêmes (pannes du serveur, ami Steam…) partent du Pi vers
APNs (`push_apns.py`) : la montre n'a qu'à s'enregistrer ici à chaque lancement.
Le lien montre ↔ League of Legends n'est plus ici (projet NexusLink).

Le serveur tourne dans ses propres threads (un par requête) et ne touche jamais
l'état de l'App : l'enregistrement passe par une fonction thread-safe.
"""

from __future__ import annotations

import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

MAX_BODY = 4096


class RemoteServer:
    """Serveur HTTP/1.1 (keep-alive) en thread démon."""

    def __init__(self, host: str, port: int, token: str = "", push_register=None):
        self.push_register = push_register   # jeton APNs -> bool (thread-safe)
        self.token = token or ""
        self._httpd = ThreadingHTTPServer((host, port), self._handler_class())
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]

    def start(self) -> None:
        threading.Thread(target=self._httpd.serve_forever, name="remote-api",
                         daemon=True).start()
        auth = "jeton requis" if self.token else "ouverte (aucun jeton)"
        print(f"[remote] API HTTP en écoute sur le port {self.port} ({auth})")

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    def _handler_class(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"   # connexion gardée ouverte (latence)

            def log_message(self, *args):    # pas une ligne de journal par requête
                pass

            def _send(self, status: int, obj: dict) -> None:
                body = json.dumps(obj, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _authorized(self) -> bool:
                if not server.token:
                    return True
                given = self.headers.get("Authorization", "")
                ok = hmac.compare_digest(given.encode(), f"Bearer {server.token}".encode())
                if not ok:
                    self._send(401, {"ok": False, "error": "jeton invalide"})
                return ok

            def do_GET(self):
                self._send(404, {"ok": False, "error": "route inconnue"})

            def do_POST(self):
                if urlparse(self.path).path != "/push/register":
                    return self._send(404, {"ok": False, "error": "route inconnue"})
                if not self._authorized():
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    length = -1
                if not 0 <= length <= MAX_BODY:   # a negative length would block the read
                    return self._send(413 if length > 0 else 400,
                                      {"ok": False, "error": "corps invalide"})
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except json.JSONDecodeError:
                    return self._send(400, {"ok": False, "error": "JSON invalide"})
                ok = bool(isinstance(body, dict) and server.push_register
                          and server.push_register(str(body.get("token", ""))))
                self._send(200 if ok else 400, {"ok": ok})

        return Handler
