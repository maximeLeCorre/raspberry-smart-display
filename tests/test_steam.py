"""Module Steam : analyse des réponses Steam, résumé des succès, session (début, fin,
bilan) côté Pi, et lectures locales de l'agent (nvidia-smi, manifeste)."""

from __future__ import annotations

import time

import pygame
import pytest

from modules.steam import steam_web
from modules.steam.art import accent_from, adaptive_veil
from modules.steam.session import Session, fmt_duration
from test_remote_api import app, push  # noqa: F401


def test_fmt_duration():
    assert fmt_duration(12 * 60 + 30) == "12 min"
    assert fmt_duration(72 * 60) == "1 h 12"
    assert fmt_duration(-5) == "0 min"


def test_parse_store_et_api():
    data = {"367520": {"success": True, "data": {"name": "Hollow Knight", "background_raw": "raw",
                                                 "background": "gen", "header_image": "h"}}}
    assert steam_web.parse_appdetails(367520, data) == {"name": "Hollow Knight", "background": "raw", "header": "h"}
    assert steam_web.parse_appdetails(1, {"1": {"success": False}}) is None
    assert steam_web.parse_player_count({"response": {"player_count": 4881, "result": 1}}) == 4881
    assert steam_web.parse_player_count({"response": {"result": 42}}) is None
    pct = steam_web.parse_global_percents({"achievementpercentages": {"achievements": [
        {"name": "A", "percent": "71.2"}, {"name": "B", "percent": 6.8}, {"name": "C"}]}})
    assert pct == {"A": 71.2, "B": 6.8}
    assert steam_web.parse_player_achievements({"playerstats": {"success": False}}) is None
    mine = steam_web.parse_player_achievements({"playerstats": {"success": True, "achievements": [
        {"apiname": "A", "achieved": 1, "unlocktime": 100}, {"apiname": "B", "achieved": 0, "unlocktime": 0}]}})
    assert mine == {"A": 100, "B": 0}
    assert steam_web.parse_playtime(5, {"response": {"games": [{"appid": 5, "playtime_forever": 2850}]}}) == 2850


def test_amis_tries_et_etat_ecrit():
    data = {"response": {"players": [
        {"personaname": "Zoé", "personastate": 3},
        {"personaname": "Hugo", "personastate": 1, "gameid": "504230", "gameextrainfo": "Celeste"},
        {"personaname": "Léa", "personastate": 1, "gameid": "367520", "gameextrainfo": "Hollow Knight"},
        {"personaname": "Absent", "personastate": 0},
        {"personaname": "Sam", "personastate": 1}]}}
    friends = steam_web.parse_friends(data, 367520)
    assert [f["name"] for f in friends] == ["Léa", "Hugo", "Sam", "Zoé", "Absent"]
    assert friends[0]["same"] and friends[3]["state"] == "absent"
    assert friends[4]["state"] == "hors ligne" and friends[4]["rank"] == 4     # en bas de la liste


@pytest.mark.parametrize("title, desc, lang, expected", [
    ("112% Completion Walkthrough with Maps", "", 0, "en"),
    ("Hallownest Map", "", 0, "en"),
    ("Guide complet des succès", "", 0, "fr"),
    ("Как пройти за 5 часов", "", 0, "autre"),            # écriture non latine déclarée « anglais »
    ("Como conseguir novia si eres jugador", "", 0, "es"),  # espagnol déclaré « anglais »
    ("El real Excel de 112%", "", 5, "autre"),
    ("Tous les emplacements des larves", "", 2, "fr"),
])
def test_langue_des_guides(title, desc, lang, expected):
    assert steam_web.guide_language(title, desc, lang) == expected


def test_pseudo_sans_emoji():
    assert steam_web.clean_name("Cara \U0001F338") == "Cara"
    assert steam_web.clean_name("Zoé ★ 92") == "Zoé 92"
    assert steam_web.clean_name("\U0001F525") == "?"


def test_guides_filtres_et_note():
    data = {"response": {"publishedfiledetails": [
        {"file_type": 9, "publishedfileid": "1", "title": " Guide 112 % ",
         "vote_data": {"votes_up": 97, "votes_down": 3}, "lifetime_favorited": 18000},
        {"file_type": 0, "publishedfileid": "2", "title": "Un mod"},
        {"file_type": 10, "publishedfileid": "3", "title": "Larves", "vote_data": {}}]}}
    guides = steam_web.parse_guides(data)
    assert [g["id"] for g in guides] == ["1", "3"] and guides[0]["lang"] == "en"
    assert guides[0]["title"] == "Guide 112 %" and guides[0]["positive"] == 97
    assert guides[1]["positive"] is None


def test_resume_des_succes():
    s = Session(1, "Jeu", started=1000)
    s.ach = {"schema": {"A": {"name": "Alpha", "desc": "", "hidden": False, "icon": "", "icongray": ""},
                        "B": {"name": "Bêta", "desc": "", "hidden": True, "icon": "", "icongray": ""},
                        "C": {"name": "Gamma", "desc": "", "hidden": False, "icon": "", "icongray": ""}},
             "mine": {"A": 1500, "B": 0, "C": 500}, "percents": {"A": 71.0, "B": 40.0, "C": 6.5}}
    a = s.achievements()
    assert (a["total"], a["unlocked"]) == (3, 2)
    assert [x["name"] for x in a["session"]] == ["Alpha"]       # débloqué après le lancement
    assert [x["name"] for x in a["missing"]] == ["Bêta"]
    assert a["rarest"]["name"] == "Gamma"
    s.ach["mine"] = None                                        # pas de clé / profil privé
    assert s.achievements()["mine"] is False


def test_succes_filtres_et_tris():
    from modules.steam.session import filter_sort
    items = [{"api": "A", "name": "Bravo", "when": 200, "pct": 70.0},
             {"api": "B", "name": "alpha", "when": 0, "pct": 5.0},
             {"api": "C", "name": "Charlie", "when": 100, "pct": 2.0},
             {"api": "D", "name": "Delta", "when": 0, "pct": 50.0},
             {"api": "E", "name": "Echo", "when": 0, "pct": None}]

    def names(filt, sort):
        return [i["api"] for i in filter_sort(items, filt, sort)]
    assert names("all", "recent") == ["A", "C", "D", "B", "E"]     # obtenus récents, puis les plus faciles
    assert names("got", "recent") == ["A", "C"]                    # « masquer les non obtenus »
    assert names("todo", "rare") == ["B", "D", "E"]                # « masquer les obtenus », % inconnu en dernier
    assert names("all", "common") == ["A", "D", "B", "C", "E"]
    assert names("all", "az") == ["B", "A", "C", "D", "E"]


def test_onglet_succes_navigation(app, monkeypatch):
    steam = app.modules["steam"]
    monkeypatch.setattr(steam, "_load_art", lambda appid: None)
    monkeypatch.setattr(steam, "icon", lambda url: None)
    push(app, type="_connected")
    push(app, **_steam_msg({"appId": 1, "name": "X", "startedAt": time.time() - 60}))
    time.sleep(0.2)
    names = [f"S{i:02d}" for i in range(20)]
    steam.session.ach = {"schema": {n: {"name": n, "desc": "", "hidden": n == "S19", "icon": "", "icongray": ""}
                                    for n in names},
                         "mine": {n: (1000 + i if i < 3 else 0) for i, n in enumerate(names)},
                         "percents": {n: 90.0 - i for i, n in enumerate(names)}}
    screen = app.screens["steam"]
    screen.show_tab("succes")
    surface = pygame.Surface((800, 480))
    screen.draw(surface)
    option = {v: r for r, k, v in screen._zones if k == "ach_option"}
    screen.handle_touch(option[("ach_filter", "todo")].center)     # masquer les obtenus
    assert screen.ach_filter == "todo" and screen.ach_top == 0
    screen.draw(surface)
    down = [(r, v) for r, k, v in screen._zones if k == "scroll" and v[0] == "ach_top"]
    screen.handle_touch(down[-1][0].center)
    assert screen.ach_top == 8                                      # page suivante (17 à obtenir)
    screen.draw(surface)


def test_actus_officielles_et_texte_propre():
    data = {"appnews": {"newsitems": [
        {"gid": "1", "title": "Patch 1.5 Now Live", "date": 200, "feedname": "steam_community_announcements",
         "tags": ["patchnotes"], "contents": "[h2]Patch Notes[/h2][list][*][p]Fixed a bug[/p][*]Added &amp; more[/list]"
                                              "[img]{STEAM_CLAN_IMAGE}/x.png[/img]"},
        {"gid": "2", "title": "Article de presse", "date": 300, "feedname": "pcgamer", "contents": "x"},
        {"gid": "3", "title": "Soldes", "date": 100, "feedname": "steam_community_announcements", "contents": "<p>Hi</p>"}]}}
    news = steam_web.parse_news(data)
    assert [n["id"] for n in news] == ["1", "3"]                 # officielles seulement, récentes d'abord
    assert news[0]["kind"] == "Notes de mise à jour" and news[1]["kind"] == "Annonce"
    assert news[0]["text"] == "Patch Notes\n• Fixed a bug\n• Added & more"


def test_actus_nouvelles_depuis_la_derniere_session():
    s = Session(1, "Jeu", started=10 * 86400)
    s.news = [{"date": 9 * 86400 + 5}, {"date": 8 * 86400}, {"date": 1 * 86400}]
    s.since = 9 * 86400                                            # session précédente finie là
    assert len(s.new_news()) == 1
    s.since = 0                                                    # jamais vu : 7 derniers jours
    assert len(s.new_news()) == 2


def test_ami_qui_lance_le_meme_jeu():
    s = Session(1, "Jeu", started=0)
    lea = {"id": "1", "name": "Léa", "same": True}
    hugo = {"id": "2", "name": "Hugo", "same": True}
    assert s.friend_arrivals([lea], now=100) == []                 # 1er relevé : y jouait déjà
    assert s.friend_arrivals([lea, hugo], now=160) == [hugo]
    assert s.recent_arrival(now=200) == "Hugo"
    assert s.recent_arrival(now=160 + 601) == ""                   # passé 10 min


def test_notification_montre_ami_arrive(app, monkeypatch):
    steam = app.modules["steam"]
    monkeypatch.setattr(steam, "_load_art", lambda appid: None)
    sent = []
    monkeypatch.setattr(app.push, "notify", lambda aps, **kw: sent.append(aps))
    push(app, type="_connected")
    push(app, **_steam_msg({"appId": 1, "name": "Hollow Knight", "startedAt": time.time() - 60}))
    time.sleep(0.2)
    lea = {"id": "1", "name": "Léa", "state": "en ligne", "game": "Hollow Knight", "same": True, "rank": 0}
    steam._set(1, "friends", [])
    steam._set(1, "friends", [lea])
    assert [a["alert"]["title"] for a in sent] == ["Léa a lancé Hollow Knight"]
    screen = app.screens["steam"]
    screen.show_tab("actus")
    steam._set(1, "news", [{"id": "1", "title": "Patch", "date": int(time.time()), "kind": "Annonce",
                            "text": "\n".join(f"ligne {i}" for i in range(40))}])
    screen.draw(pygame.Surface((800, 480)))
    pages = [v for _r, k, v in screen._zones if k == "scroll" and v[0] == "news_line"]
    assert pages                                                   # texte long : lecture paginée


def test_voile_adaptatif_et_accent():
    dark = pygame.Surface((10, 10))
    dark.fill((20, 25, 40))
    light = pygame.Surface((10, 10))
    light.fill((200, 200, 200))
    assert adaptive_veil(dark, 0.5) == 0
    assert adaptive_veil(light, 0.5) == 0.5
    red = pygame.Surface((24, 14))
    red.fill((200, 30, 30))
    r, g, b = accent_from(red)
    assert r > g and r > b                                      # teinte du jeu, éclaircie
    assert accent_from(None) == accent_from(dark)              # image terne : accent par défaut


def _wait(cond, timeout=3.0):
    """La boucle de l'app tourne dans un thread (transition animée comprise)."""
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        time.sleep(0.02)
    return cond()


def _steam_msg(game=None, perf=None):
    return dict(type="steam", game=game, steamId="", perf=perf, shots=[])


def test_session_accueil_puis_bilan(app, monkeypatch):
    steam = app.modules["steam"]
    monkeypatch.setattr(steam, "_load_art", lambda appid: None)       # pas de réseau
    monkeypatch.setattr(steam.web, "playtime", lambda *a: None)
    monkeypatch.setattr(steam.web, "guides", lambda *a: None)
    monkeypatch.setattr(steam.web, "achievements", lambda *a: None)
    push(app, type="_connected")
    push(app, type="set_screen", screen="default")
    game = {"appId": 367520, "name": "Hollow Knight", "startedAt": time.time() - 3600}
    perf = {"cpu": 30, "ram": [9.8, 32.0], "disk": 200,
            "gpu": {"name": "GPU", "util": 60, "temp": 90, "power": 100.0, "vram": [3.0, 8.0]}}
    push(app, **_steam_msg(game, perf))
    assert _wait(lambda: steam.gpu_hot()) and app.current.name == "steam"
    home = app.screens["default"]
    home.enter()
    home.draw(pygame.Surface((800, 480)))
    assert "steam" in [tid for tid, _ in home._tiles]
    title, sub = home._tile_state("steam")[:2]
    assert title == "En jeu" and "GPU chaud" in sub                # état écrit, pas que coloré
    push(app, **_steam_msg())                                      # jeu fermé après 1 h
    assert _wait(lambda: app.current.name == "steam_recap")
    assert steam.session is None and steam.last.gpu_max == 90
    home.draw(pygame.Surface((800, 480)))
    assert "steam" in [tid for tid, _ in home._tiles]               # session gardée : tuile des stats
    assert home._tile_state("steam")[0] == "Steam"


def test_session_courte_sans_bilan(app, monkeypatch):
    steam = app.modules["steam"]
    monkeypatch.setattr(steam, "_load_art", lambda appid: None)
    monkeypatch.setattr(steam.web, "playtime", lambda *a: None)
    monkeypatch.setattr(steam.web, "guides", lambda *a: None)
    monkeypatch.setattr(steam.web, "achievements", lambda *a: None)
    push(app, type="_connected")
    push(app, **_steam_msg({"appId": 1, "name": "X", "startedAt": time.time() - 60}))
    push(app, **_steam_msg())
    assert _wait(lambda: steam.session is None and app.current.name == "default")


def test_ecran_du_jeu_en_avant_sans_retour_auto(app, monkeypatch):
    steam = app.modules["steam"]
    monkeypatch.setattr(steam, "_load_art", lambda appid: None)
    monkeypatch.setattr(steam.web, "playtime", lambda *a: None)
    monkeypatch.setattr(steam.web, "guides", lambda *a: None)
    push(app, type="_connected")
    push(app, type="set_screen", screen="default")
    push(app, **_steam_msg({"appId": 1, "name": "X", "startedAt": time.time() - 60}))
    assert _wait(lambda: app.current.name == "steam")              # jeu lancé : son écran en avant
    app.manual_screen = "steam"                                    # même ouvert depuis la tuile
    app._last_input -= 3600
    app._idle_return_check()
    assert app.current.name == "steam" and app._idle_left is None  # pas de retour au bout de 5 min
    app.do_action(app.current.handle_touch((740, 25)))            # bouton RETOUR
    assert app.current.name == "default"                           # -> accueil, et il y reste
    app._idle_return_check()
    assert app.current.name == "default"


def test_ecran_du_jeu_onglets(app, monkeypatch):
    steam = app.modules["steam"]
    monkeypatch.setattr(steam, "_load_art", lambda appid: None)
    push(app, type="_connected")
    push(app, **_steam_msg({"appId": 1, "name": "X", "startedAt": time.time() - 60}))
    time.sleep(0.2)
    screen = app.screens["steam"]
    surface = pygame.Surface((800, 480))
    for tab in ("vue", "actus", "perf", "succes", "guides", "amis", "captures"):
        screen.show_tab(tab)
        screen.draw(surface)                       # sans données : messages écrits, pas d'erreur
    tabs = [rect for rect, kind, _ in screen._zones if kind == "tab"]
    screen.handle_touch(tabs[2].center)
    assert screen.tab == "perf"


def test_liste_d_amis_deroulante_et_fiche(app, monkeypatch):
    steam = app.modules["steam"]
    monkeypatch.setattr(steam, "_load_art", lambda appid: None)
    push(app, type="_connected")
    push(app, **_steam_msg({"appId": 1, "name": "X", "startedAt": time.time() - 60}))
    time.sleep(0.2)
    steam.session.friends = [{"id": str(i), "name": f"Ami {i}", "state": "hors ligne" if i > 2 else "en ligne",
                              "game": "X" if i == 0 else "", "same": i == 0, "rank": 0 if i == 0 else 2 if i <= 2 else 4}
                             for i in range(12)]
    screen = app.screens["steam"]
    screen.show_tab("amis")
    surface = pygame.Surface((800, 480))
    screen.draw(surface)
    down = [(r, v) for r, k, v in screen._zones if k == "scroll"]
    assert down and down[-1][1][1] > 0                       # il reste des amis plus bas
    screen.handle_touch(down[-1][0].center)
    assert screen.friend_top > 0
    screen.friend_top = 0
    screen.draw(surface)
    first = next(r for r, k, v in screen._zones if k == "friend" and v == "0")
    screen.handle_touch(first.center)                        # fiche de l'ami sur le même jeu
    screen.draw(surface)
    actions = [v for _r, k, v in screen._zones if k == "friend_action"]
    assert actions == [("chat", "0"), ("join", "0")]
    sent = []
    monkeypatch.setattr(app.server, "send", lambda obj: sent.append(obj) or True)
    rect = next(r for r, k, v in screen._zones if k == "friend_action" and v[0] == "chat")
    screen.handle_touch(rect.center)
    assert sent == [{"type": "steam_friend", "action": "chat", "steamId": "0"}]


@pytest.mark.parametrize("line, util, vram", [
    ("NVIDIA GeForce RTX 3070 Ti, 61, 68, 1712, 8192, 145.2", 61.0, [1.7, 8.0]),
    ("NVIDIA GeForce RTX 3070 Ti, [N/A], 68, 1712, 8192, [N/A]", None, [1.7, 8.0]),
])
def test_agent_nvidia_smi(line, util, vram):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pc_agent"))
    import steam_local
    gpu = steam_local.parse_nvidia_smi(line)
    assert gpu["util"] == util and gpu["vram"] == vram and gpu["temp"] == 68.0
    assert steam_local.parse_nvidia_smi("garbage") is None
    assert steam_local.parse_manifest_name('"AppState"\n{\n\t"appid"\t"367520"\n\t"name"\t"Hollow Knight"\n') \
        == "Hollow Knight"
