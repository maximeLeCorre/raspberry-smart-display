"""Écran de sélection (ARAM Chaos) : choix de départ et échange du banc au toucher.

Bug du 29/12 : un dossier de joueur ouvert (toucher sa ligne) restait affiché
d'une sélection à l'autre et cachait choix et banc → plus rien à toucher.
"""

from __future__ import annotations

import pytest

import app as app_module
from config import load_config
from icon_cache import IconCache
from modules.league import module as league_module
from push_apns import PushSender
from store import Store

ME = {"riotId": "Moi#EUW", "gameName": "Moi", "tagLine": "EUW", "isSelf": True}
MATE = {"riotId": "Ami#EUW", "gameName": "Ami", "tagLine": "EUW", "championId": 21,
        "championName": "Miss Fortune"}
CHOICE = {"queueId": 2400, "gameMode": "KIWI", "rerolls": 0,
          "players": [{**ME, "championId": 0, "championName": ""}, MATE],
          "choices": [{"championId": 233, "championName": "Briar"},
                      {"championId": 893, "championName": "Aurora"}],
          "bench": [], "timer": {"phase": "Sélection", "left": 15}}
BENCH = {**CHOICE, "choices": [],
         "players": [{**ME, "championId": 893, "championName": "Aurora"}, MATE],
         "bench": [{"championId": 84, "championName": "Akali"},
                   {"championId": 221, "championName": "Zeri"}]}


@pytest.fixture
def app(tmp_path, free_port, monkeypatch):
    monkeypatch.setattr(league_module, "Store", lambda: Store(tmp_path / "t.db"))
    monkeypatch.setattr(league_module, "IconCache", lambda: IconCache(tmp_path / "i.db"))
    monkeypatch.setattr(app_module, "PushSender",
                        lambda cfg: PushSender(cfg, db_path=tmp_path / "p.db"))
    cfg = load_config(app_module.__file__.replace("app.py", "config.toml"))
    cfg.setdefault("server", {})["host"] = ""
    cfg.setdefault("weather", {})["enabled"] = False
    cfg["remote"] = {"enabled": False}
    a = app_module.App(cfg, fullscreen=False, scale=1, monitor=None, debug=False,
                       host="127.0.0.1", port=free_port)
    league = a.modules["league"]
    league.sync_lcu = lambda: None
    league.request_player_info = lambda *_a: None     # pas d'API Web en test
    league.request_splash = lambda *_a: None
    a.sent = []
    a.server.send = lambda obj: a.sent.append(obj) or True   # agent factice
    a._on_network({"type": "_connected"})
    yield a
    a.shutdown()


def start_select(app, payload):
    app._on_network({"type": "set_screen", "screen": "champselect"})
    app._on_network({"type": "data", "screen": "champselect", "payload": payload})
    screen = app.current
    assert screen.name == "champselect"
    screen.draw(app.surface)
    return screen


def touch_champion(app, screen, cid):
    """Touche la cellule du champion `cid` (choix ou banc) telle que dessinée."""
    rect = next(r for r, _action, c in screen._champ_rects if c == cid)
    app._dispatch_touch(rect.center)


def actions(app):
    return [m for m in app.sent if m.get("type") == "lcu_action"]


def end_select(app):
    app._on_network({"type": "set_screen", "screen": "lol"})


def test_choix_de_depart_au_toucher(app):
    screen = start_select(app, CHOICE)
    assert {(a, c) for _r, a, c in screen._champ_rects} == {("pick", 233), ("pick", 893)}
    touch_champion(app, screen, 893)
    assert actions(app) == [{"type": "lcu_action", "action": "pick", "championId": 893}]


def test_echange_du_banc_au_toucher(app):
    screen = start_select(app, BENCH)
    assert {(a, c) for _r, a, c in screen._champ_rects} == {("swap", 84), ("swap", 221)}
    touch_champion(app, screen, 221)
    assert actions(app) == [{"type": "lcu_action", "action": "swap", "championId": 221}]


def open_dossier(app, screen, riot_id):
    rect = next(r for r, p in screen._rows if p.get("riotId") == riot_id)
    app._dispatch_touch(rect.center)
    screen.draw(app.surface)
    assert screen.selected_puuid == riot_id and not screen._champ_rects


def test_dossier_ouvert_ne_cache_pas_la_selection_suivante(app):
    screen = start_select(app, BENCH)
    open_dossier(app, screen, "Moi#EUW")      # on regarde son propre dossier…
    end_select(app)
    screen = start_select(app, CHOICE)         # … partie suivante : choix visibles
    touch_champion(app, screen, 233)
    assert actions(app)[-1] == {"type": "lcu_action", "action": "pick", "championId": 233}


def test_dossier_d_un_joueur_parti_est_referme(app):
    screen = start_select(app, BENCH)
    open_dossier(app, screen, "Ami#EUW")
    # Même écran, équipe différente (le dossier n'a plus de ligne pour se refermer).
    app._on_network({"type": "data", "screen": "champselect",
                     "payload": {**BENCH, "players": BENCH["players"][:1]}})
    screen.draw(app.surface)
    touch_champion(app, screen, 84)
    assert actions(app) == [{"type": "lcu_action", "action": "swap", "championId": 84}]


def test_choix_proposes_referment_le_dossier(app):
    screen = start_select(app, {**CHOICE, "choices": []})
    open_dossier(app, screen, "Ami#EUW")
    app._on_network({"type": "data", "screen": "champselect", "payload": CHOICE})
    screen.draw(app.surface)
    touch_champion(app, screen, 893)
    assert actions(app) == [{"type": "lcu_action", "action": "pick", "championId": 893}]
