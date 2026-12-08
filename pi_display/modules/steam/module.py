"""Module « steam » : l'écran prend les couleurs du jeu Steam lancé sur le PC.

L'agent (`sources/steam.py`, local, sans clé) envoie `steam{game, steamId, perf,
shots}` : jeu en cours (registre Steam), perfs du PC, captures F12 de la session.
Le Pi fait l'internet (`steam_web.py`) : fond de la page magasin + logo
(`art.py`, cache `steam.db`), joueurs en ligne, succès, temps de jeu, amis,
guides (clé `STEAM_API_KEY` du .env du Pi pour ces trois derniers).

Pendant le jeu : accueil habillé (fond, logo, carte « En jeu », tuile du jeu →
écran `steam` à onglets). À la fermeture (session ≥ `[steam] recap_min_minutes`) :
écran `steam_recap`. Un toucher sur « Ouvrir sur le PC » d'un guide → `steam_open`
(l'agent l'ouvre dans le navigateur de Steam).
"""

from __future__ import annotations

import base64
import time
from collections import deque

import pygame

from config import load_steam_key
from modules.base import Module
from modules.steam.art import ArtCache, DEFAULT_ACCENT, accent_from, compose, load_image
from modules.steam.session import Session, fmt_duration
from modules.steam.steam_screen import SteamRecapScreen, SteamScreen
from modules.steam.steam_web import GUIDE_URL, SteamWeb

PLAYERS_SECONDS = 120
ACHIEVEMENTS_SECONDS = 120
FRIENDS_SECONDS = 60
NEWS_SECONDS = 30 * 60
PERF_HISTORY_SECONDS = 30 * 60
MAX_SHOTS = 8
SCREEN = (800, 480)


class SteamModule(Module):
    name = "steam"
    screens = [SteamScreen, SteamRecapScreen]

    def __init__(self, app):
        super().__init__(app)
        cfg = app.config.get("steam", {})
        self.web = SteamWeb(load_steam_key(), cfg.get("guide_languages", ["fr", "en"]))
        self.config_steam_id = str(cfg.get("steam_id", "")).strip()
        self.home_veil = float(cfg.get("home_veil", 0.3))
        self.screen_veil = float(cfg.get("screen_veil", 0.55))
        self.screen_blur = int(cfg.get("screen_blur", 4))
        self.recap_min = float(cfg.get("recap_min_minutes", 5)) * 60
        self.gpu_alert = float(cfg.get("gpu_temp_alert", 85))
        self.notify_friends = bool(cfg.get("notify_friends", True))
        self.cache = ArtCache()
        self.agent_steam_id = ""
        self.session: Session | None = None     # jeu en cours, sinon None
        self.last: Session | None = None        # dernière session (bilan, captures)
        self.perf: dict | None = None
        self.perf_hist: deque = deque()         # (t, cpu, gpu util, gpu °C)
        self.shot_images: dict[str, pygame.Surface] = {}
        self._shot_requested: set[str] = set()
        self.icons: dict[str, pygame.Surface | None] = {}
        # Habillage du jeu affiché (None = images pas encore là) ; `home_art` seulement en jeu.
        self.home_art: pygame.Surface | None = None
        self.screen_art: pygame.Surface | None = None
        self.logo: pygame.Surface | None = None
        self.accent = DEFAULT_ACCENT
        self.version = 0          # change à chaque nouvelle donnée (redessin des écrans)
        self.theme_version = 0    # change quand l'habillage de l'accueil change

    # ------------------------------------------------------------ état
    @property
    def steam_id(self) -> str:
        return self.config_steam_id or self.agent_steam_id

    @property
    def shown(self) -> Session | None:
        """Session affichée par l'écran du jeu : en cours, sinon la dernière."""
        return self.session or self.last

    def _changed(self, theme: bool = False) -> None:
        self.version += 1
        if theme:
            self.theme_version += 1

    def gpu_hot(self) -> bool:
        gpu = (self.perf or {}).get("gpu") or {}
        return gpu.get("temp") is not None and gpu["temp"] >= self.gpu_alert

    # ------------------------------------------------------------ messages
    def on_message(self, msg: dict) -> bool:
        if msg.get("type") == "steam":
            self._on_steam(msg)
            return True
        if msg.get("type") == "steam_shot":
            self._on_shot(msg)
            return True
        return False

    def route_screen(self, screen: str) -> str:
        # Jeu Steam lancé : son écran remplace l'accueil en mode auto (League garde ses écrans).
        if screen == "default" and self.session is not None and "steam" in self.app.screens:
            return "steam"
        return screen

    def on_disconnected(self) -> None:
        if self.session is not None:          # PC éteint en jeu : pas de bilan
            self._end_session(recap=False)
        self.perf = None

    def _on_steam(self, msg: dict) -> None:
        self.agent_steam_id = str(msg.get("steamId") or "")
        game = msg.get("game") or None
        appid = int((game or {}).get("appId") or 0)
        if self.session is not None and self.session.appid != appid:
            self._end_session(recap=True)
        if appid and self.session is None:
            self._start_session(appid, str(game.get("name") or ""),
                                float(game.get("startedAt") or time.time()))
        if self.session is None:
            self.perf = None
            return
        self.perf = msg.get("perf") or None
        self._record_perf(time.time())
        shots = [s for s in msg.get("shots") or [] if s.get("name")][:MAX_SHOTS]
        if [s["name"] for s in shots] != [s["name"] for s in self.session.shots]:
            self.session.shots = shots
            for s in shots:
                self._request_shot(s["name"])
        self._changed()

    def _record_perf(self, now: float) -> None:
        if not self.perf:
            return
        gpu = self.perf.get("gpu") or {}
        self.perf_hist.append((now, self.perf.get("cpu"), gpu.get("util"), gpu.get("temp")))
        while self.perf_hist and now - self.perf_hist[0][0] > PERF_HISTORY_SECONDS:
            self.perf_hist.popleft()
        if gpu.get("temp") is not None:
            s = self.session
            s.gpu_max = max(s.gpu_max or 0, gpu["temp"])

    # ------------------------------------------------------------ sessions
    def _start_session(self, appid: int, name: str, started: float) -> None:
        print(f"[steam] Jeu lancé : {name or appid} ({appid})")
        self.session = Session(appid, name, started)
        self.session.since = self.cache.last_played(appid)     # actus « nouvelles » depuis
        self.perf_hist.clear()
        self.shot_images.clear()
        self._shot_requested.clear()
        self.home_art = self.screen_art = self.logo = None
        self.accent = DEFAULT_ACCENT
        self._load_art(appid)
        current = self.app.current.name if self.app.current else ""
        if current == "default":              # rien d'autre devant : l'écran du jeu passe en avant
            self.app.manual_screen = None
            self.app.set_screen("steam", animate=True)
        self.app.async_call(lambda: self.web.playtime(appid, self.steam_id),
                            lambda m: self._set(appid, "playtime", m))
        self.app.async_call(lambda: self.web.guides(appid), lambda g: self._set(appid, "guides", g))
        self._changed(theme=True)

    def _end_session(self, recap: bool) -> None:
        s = self.session
        s.ended = time.time()
        self.cache.set_last_played(s.appid, s.ended)
        self.session, self.last = None, s
        self.home_art = None          # l'accueil reprend son fond ; l'écran du jeu garde le sien (bilan)
        print(f"[steam] Jeu fermé : {s.name} ({fmt_duration(s.duration())})")
        # Derniers succès débloqués avant la fermeture (pour le bilan).
        appid, sid = s.appid, self.steam_id
        self.app.async_call(lambda: self.web.achievements(appid, sid),
                            lambda a: self._set_last(s, "ach", a))
        self._changed(theme=True)
        current = self.app.current.name if self.app.current else ""
        if recap and s.duration() >= self.recap_min and current in ("default", "steam"):
            self.app.manual_screen = "steam_recap"
            self.app.set_screen("steam_recap")
        elif current == "steam":
            self.app.manual_screen = None
            self.app.set_screen("default")

    def _set(self, appid: int, attr: str, value) -> None:
        s = self.session
        if s is None or s.appid != appid:
            return
        s.tried.add(attr)
        if value is None:
            self._changed()
            return
        setattr(s, attr, value)
        if attr == "players":
            s.players_hist.append((time.time(), value))
        elif attr == "friends":
            for f in s.friend_arrivals(value, time.time()):
                self._notify_arrival(s, f)
        self._changed()

    def _notify_arrival(self, s: Session, friend: dict) -> None:
        """Un ami vient de lancer le même jeu : carte « En jeu » de l'accueil + montre."""
        print(f"[steam] {friend['name']} a lancé {s.name}")
        if self.notify_friends:
            self.app.push.notify({"alert": {"title": f"{friend['name']} a lancé {s.name}",
                                            "body": "Vous jouez au même jeu"},
                                  "sound": "default", "category": "FRIEND_INFO"},
                                 collapse_id=f"steam-{friend['id']}"[:64], ttl=600)

    def _set_last(self, s: Session, attr: str, value) -> None:
        if value is not None:
            setattr(s, attr, value)
            self._changed()

    def tick(self) -> None:
        s = self.session
        if s is None:
            return
        now = time.monotonic()
        appid, sid = s.appid, self.steam_id
        jobs = (("players", PLAYERS_SECONDS, lambda: self.web.player_count(appid)),
                ("ach", ACHIEVEMENTS_SECONDS, lambda: self.web.achievements(appid, sid)),
                ("friends", FRIENDS_SECONDS, lambda: self.web.friends(appid, sid)),
                ("news", NEWS_SECONDS, lambda: self.web.news(appid)))
        for attr, every, fn in jobs:
            if now >= s.due.get(attr, 0):
                s.due[attr] = now + every
                self.app.async_call(fn, lambda v, a=attr: self._set(appid, a, v))

    # ------------------------------------------------------------ images
    def _load_art(self, appid: int) -> None:
        def fetch():
            raw = self.cache.get(appid, "background")
            if raw is None:
                info = self.web.appdetails(appid) or {}
                raw = b""
                for url in (info.get("background"), self.web.cdn(appid, "library_hero.jpg"),
                            info.get("header")):
                    data = self.web.image(url) if url else None
                    if data and load_image(data) is not None:     # WebP illisible → suivant
                        raw = data
                        break
                self.cache.put(appid, "background", raw)
                if info.get("name"):
                    self.cache.put(appid, "name", info["name"].encode())
            logo = self.cache.get(appid, "logo")
            if logo is None:
                logo = self.web.image(self.web.cdn(appid, "logo.png")) or b""
                self.cache.put(appid, "logo", logo)
            name = (self.cache.get(appid, "name") or b"").decode()
            return load_image(raw), load_image(logo), name
        self.app.async_call(fetch, lambda res: self._art_ready(appid, res))

    def _art_ready(self, appid: int, res) -> None:
        s = self.session
        if s is None or s.appid != appid or not res:
            return
        image, logo, name = res
        if name and not s.name:
            s.name = name
        if image is not None:
            self.home_art = compose(image, SCREEN, self.home_veil, 0)
            self.screen_art = compose(image, SCREEN, self.screen_veil, self.screen_blur)
            self.accent = accent_from(image.convert())
        if logo is not None:
            logo = logo.convert_alpha()
            self.logo = logo.subsurface(logo.get_bounding_rect()).copy()   # sans le transparent autour
        self._changed(theme=True)

    def logo_fit(self, max_w: int, max_h: int) -> pygame.Surface | None:
        if self.logo is None:
            return None
        w, h = self.logo.get_size()
        k = min(max_w / w, max_h / h)
        return pygame.transform.smoothscale(self.logo, (max(1, round(w * k)), max(1, round(h * k))))

    def icon(self, url: str) -> pygame.Surface | None:
        """Icône de succès (64 px) téléchargée à la demande, gardée en mémoire."""
        if not url:
            return None
        if url not in self.icons:
            self.icons[url] = None
            self.app.async_call(lambda: load_image(self.web.image(url)),
                                lambda img: self._icon_ready(url, img))
        return self.icons[url]

    def _icon_ready(self, url: str, img) -> None:
        if img is not None:
            self.icons[url] = img.convert()
            self._changed()

    def _request_shot(self, name: str) -> None:
        if name in self._shot_requested or not self.app.agent_connected:
            return
        self._shot_requested.add(name)
        self.app.server.send({"type": "steam_shot_request", "name": name})

    def _on_shot(self, msg: dict) -> None:
        name = str(msg.get("name") or "")
        try:
            raw = base64.b64decode(msg.get("jpeg") or "")
        except (ValueError, TypeError):
            return
        self.app.async_call(lambda: load_image(raw), lambda img: self._shot_ready(name, img))

    def _shot_ready(self, name: str, img) -> None:
        if img is not None:
            self.shot_images[name] = img.convert()
            self._changed()

    # ------------------------------------------------------------ actions
    def open_screen(self) -> None:
        self.app.manual_screen = "steam"
        self.app.set_screen("steam")

    def friend_action(self, action: str, steam_id: str) -> bool:
        """`chat` = fenêtre de discussion Steam sur le PC ; `join` = rejoindre sa partie.
        (Inviter dans un jeu n'existe pas hors du jeu : seul le jeu peut le faire.)"""
        if not self.app.agent_connected or action not in ("chat", "join") or not steam_id.isdigit():
            return False
        return bool(self.app.server.send({"type": "steam_friend", "action": action, "steamId": steam_id}))

    def open_guide(self, guide_id: str) -> bool:
        if not self.app.agent_connected:
            return False
        return bool(self.app.server.send({"type": "steam_open", "url": GUIDE_URL.format(id=guide_id)}))
