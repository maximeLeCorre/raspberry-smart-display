"""Source « steam » : jeu Steam en cours sur le PC (moitié agent du module steam du Pi).

Ne prend jamais l'écran (`poll` → None : l'accueil du Pi s'habille aux couleurs
du jeu, League garde la main sur ses écrans). Envoie à la place un message
annexe `steam{game, steamId, perf, shots}` (`side_message`, renvoyé seulement
s'il change) : perfs relevées toutes les `PERF_SECONDS` pendant le jeu.

Requêtes du Pi : `steam_shot_request{name}` → `steam_shot{name, jpeg}` (capture
réduite en JPEG base64) ; `steam_open{url}` → ouvre un guide dans le navigateur de
Steam (`steam://openurl/…`, liens steamcommunity.com seulement) ; `steam_friend{action,
steamId}` → discussion (`chat`) ou rejoindre sa partie (`join`) dans le client Steam.
"""

from __future__ import annotations

import base64
import io
import os
import threading
import time

import steam_local
from sources.base import Source

PERF_SECONDS = 2.0
SHOT_SIZE = (960, 540)
OPEN_PREFIX = "https://steamcommunity.com/"
FRIEND_URLS = {"chat": "steam://friends/message/{id}", "join": "steam://friends/joingame/{id}"}


class SteamSource(Source):
    name = "steam"

    def __init__(self, config: dict):
        super().__init__(config)
        self._appid = 0
        self._game: dict | None = None
        self._perf: dict | None = None
        self._perf_ts = 0.0
        self._shots: list[dict] = []

    def side_message(self) -> dict | None:
        appid = steam_local.running_appid()
        if appid != self._appid:
            self._appid = appid
            self._game = ({"appId": appid, "name": steam_local.game_name(appid),
                           "startedAt": round(time.time())} if appid else None)
            self._perf, self._perf_ts, self._shots = None, 0.0, []
            print(f"[steam] Jeu en cours : {self._game['name'] or appid if self._game else 'aucun'}")
        if self._game and time.monotonic() - self._perf_ts >= PERF_SECONDS:
            self._perf_ts = time.monotonic()
            self._perf = steam_local.perf()
            self._shots = steam_local.list_screenshots(appid, self._game["startedAt"])
        return {"type": "steam", "game": self._game, "steamId": steam_local.steam_id64(),
                "perf": self._perf, "shots": self._shots}

    def handle_request(self, message: dict, sender) -> bool:
        kind = message.get("type")
        if kind == "steam_shot_request":
            name = os.path.basename(str(message.get("name") or ""))
            if name in {s["name"] for s in self._shots}:
                threading.Thread(target=self._send_shot, args=(name, sender), daemon=True).start()
            return True
        if kind == "steam_friend":
            sid, action = str(message.get("steamId") or ""), message.get("action")
            if sid.isdigit() and action in FRIEND_URLS:
                try:
                    os.startfile(FRIEND_URLS[action].format(id=sid))
                    print(f"[steam] Ami : {action}")
                except OSError as exc:
                    print(f"[steam] Action impossible : {exc}")
            return True
        if kind == "steam_open":
            url = str(message.get("url") or "")
            if url.startswith(OPEN_PREFIX):
                try:
                    os.startfile(f"steam://openurl/{url}")
                    print(f"[steam] Guide ouvert sur le PC : {url}")
                except OSError as exc:
                    print(f"[steam] Ouverture impossible : {exc}")
            return True
        return False

    def _send_shot(self, name: str, sender) -> None:
        folder = steam_local.screenshots_dir(self._appid)
        if folder is None:
            return
        try:
            from PIL import Image
            with Image.open(folder / name) as img:
                img = img.convert("RGB")
                img.thumbnail(SHOT_SIZE)
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=82)
        except (OSError, ImportError) as exc:
            print(f"[steam] Capture illisible ({name}) : {exc}")
            return
        sender.send_safe({"type": "steam_shot", "name": name,
                          "jpeg": base64.b64encode(buf.getvalue()).decode()})
