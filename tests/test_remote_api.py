"""API de la montre (enregistrement push) et actions League du Pi vérifiées sur l'état courant."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

import pygame
import pytest

import app as app_module
from config import load_config
from icon_cache import IconCache
from modules.league import module as league_module
from push_apns import PushSender
from store import Store

TOKEN = "jeton-test"
CHAMPSELECT = {"players": [{"isSelf": True, "championId": 1, "championName": "Annie"}],
               "bench": [{"championId": 22, "championName": "Ashe"}],
               "choices": [{"championId": 233, "championName": "Briar"}],
               "rerolls": 1, "timer": {"phase": "Sélection", "left": 50}}


@pytest.fixture
def app(tmp_path, free_port, monkeypatch):
    monkeypatch.setattr(league_module, "Store", lambda: Store(tmp_path / "t.db"))
    monkeypatch.setattr(league_module, "IconCache", lambda: IconCache(tmp_path / "i.db"))
    monkeypatch.setattr(app_module, "PushSender",
                        lambda cfg: PushSender(cfg, db_path=tmp_path / "p.db"))
    cfg = load_config(app_module.__file__.replace("app.py", "config.toml"))
    cfg.setdefault("server", {})["host"] = ""
    cfg.setdefault("weather", {})["enabled"] = False
    cfg["remote"] = {"enabled": True, "port": 0}
    a = app_module.App(cfg, fullscreen=False, scale=1, monitor=None, debug=False,
                       host="127.0.0.1", port=free_port, remote_token=TOKEN)
    a.modules["league"].sync_lcu = lambda: None
    sent = []
    a.server.send = lambda obj: sent.append(obj) or True   # agent factice
    a.sent = sent
    # Boucle principale réduite au traitement réseau (ce que fait `run`).
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            a._handle_network()
            time.sleep(0.01)
    threading.Thread(target=loop, daemon=True).start()
    yield a
    stop.set()
    a.shutdown()


def call(app, method, path, body=None, token=TOKEN):
    req = urllib.request.Request(f"http://127.0.0.1:{app.remote.port}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def push(app, **msg):
    app.net_queue.put(msg)


def test_jeton_requis(app):
    assert call(app, "POST", "/push/register", {"token": "ab" * 32}, token="faux")[0] == 401
    assert call(app, "POST", "/push/register", {"token": "ab" * 32}, token="")[0] == 401


def test_enregistrement_push(app):
    assert call(app, "POST", "/push/register", {"token": "zz"})[0] == 400
    assert call(app, "POST", "/push/register", {"token": "ab" * 32}) == (200, {"ok": True})
    assert "ab" * 32 in app.push.tokens()
    assert call(app, "POST", "/push/register", {"token": "ab" * 32}, token="faux")[0] == 401


def test_plus_de_route_league(app):
    # Le lien montre ↔ League est passé à NexusLink : état, actions et icônes retirés.
    assert call(app, "GET", "/state?wait=0")[0] == 404
    assert call(app, "POST", "/action", {"action": "accept"})[0] == 404
    assert call(app, "GET", "/asset/league/icon/22")[0] == 404


def test_actions_de_selection_verifiees(app):
    league = app.modules["league"]
    push(app, type="_connected")
    time.sleep(0.1)
    assert league.champ_select_action("swap", 22) == "pas en sélection"
    push(app, type="set_screen", screen="champselect")
    push(app, type="data", screen="champselect", payload=CHAMPSELECT)
    time.sleep(0.1)
    assert league.champ_select_action("swap", 99) == "champion plus sur le banc"
    assert league.champ_select_action("pick", 22) == "choix terminé"
    assert league.champ_select_action("pick", 233) is None
    assert {"type": "lcu_action", "action": "pick", "championId": 233} in app.sent


def test_choix_au_toucher_sur_l_ecran(app):
    push(app, type="_connected")
    push(app, type="set_screen", screen="champselect")
    push(app, type="data", screen="champselect", payload=CHAMPSELECT)
    time.sleep(0.1)
    screen = app.screens["champselect"]
    screen.draw(pygame.Surface((800, 480)))
    # Choix de départ seul (pas de banc) : un toucher = verrouillé.
    assert [a for _, a, _ in screen._champ_rects] == ["pick"]
    screen.handle_touch(screen._champ_rects[0][0].center)
    assert {"type": "lcu_action", "action": "pick", "championId": 233} in app.sent
    # Choix fait : ton champion, le banc (toucher = échange) et Relancer.
    screen.update_data(dict(CHAMPSELECT, choices=[]))
    app.agent_data["champselect"] = dict(CHAMPSELECT, choices=[])
    screen.draw(pygame.Surface((800, 480)))
    swap = next(r for r, a, _ in screen._champ_rects if a == "swap")
    screen.handle_touch(swap.center)
    assert {"type": "lcu_action", "action": "swap", "championId": 22} in app.sent
    screen.handle_touch(screen._reroll_rect.center)
    assert {"type": "lcu_action", "action": "reroll"} in app.sent


def test_bouton_jouer_selon_la_config(app):
    league = app.modules["league"]
    league.play()                                       # PC absent : rien
    assert not any(m.get("action") == "play" for m in app.sent)
    push(app, type="_connected")
    time.sleep(0.1)
    league.lobby_queue, league.lobby_invite = 450, "Ami#EUW"
    league.play()
    assert {"type": "lcu_action", "action": "play", "queueId": 450, "invite": ["Ami#EUW"]} in app.sent
