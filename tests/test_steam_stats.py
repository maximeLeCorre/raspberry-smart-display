"""Stats Steam : temps de jeu sur 7 jours glissants / par semaine / par mois, top du mois, succès les plus proches,
historique des sessions dans steam.db et onglet Stats de l'écran."""

from __future__ import annotations

import time
from datetime import date, datetime

import pygame

from modules.steam import stats
from modules.steam.art import ArtCache
from test_remote_api import app, push  # noqa: F401


def ts(*args) -> float:
    """Epoch d'une date-heure **locale** (les calculs sont en heure locale)."""
    return datetime(*args).timestamp()


def sess(start, end, appid=1, name="X"):
    return {"appid": appid, "name": name, "started": start, "ended": end}


NOW = ts(2026, 12, 20, 18, 0)        # dimanche 20 décembre 2026, 18 h


def test_par_jour_coupe_a_minuit():
    days = stats.per_day([sess(ts(2026, 12, 18, 23, 0), ts(2026, 12, 19, 1, 30)),
                          sess(ts(2026, 12, 19, 14, 0), ts(2026, 12, 19, 15, 0))], NOW)
    assert days == {date(2026, 12, 18): 3600, date(2026, 12, 19): 1.5 * 3600 + 3600}


def test_session_en_cours_comptee_jusqu_a_maintenant():
    days = stats.per_day([sess(ts(2026, 12, 20, 17, 0), None)], NOW)
    assert days == {date(2026, 12, 20): 3600}


def test_sept_derniers_jours_remplis_de_zeros():
    out = stats.daily([sess(ts(2026, 12, 20, 10, 0), ts(2026, 12, 20, 12, 0)),
                       sess(ts(2026, 12, 14, 10, 0), ts(2026, 12, 14, 11, 0)),
                       sess(ts(2026, 12, 13, 10, 0), ts(2026, 12, 13, 11, 0))], NOW)   # trop vieux
    assert len(out) == 7
    assert out[0] == (date(2026, 12, 14), 3600) and out[-1] == (date(2026, 12, 20), 7200)
    assert sum(v for _, v in out) == 3 * 3600


def test_sept_jours_glissants_un_lundi():
    """Un lundi, les « 7 jours » = ce lundi + les 6 jours d'avant (pas que le lundi)."""
    monday = ts(2026, 12, 28, 9, 0)
    sessions = [sess(ts(2026, 12, 22, 20, 0), ts(2026, 12, 22, 22, 0)),      # mardi d'avant : dedans
                sess(ts(2026, 12, 27, 23, 30), ts(2026, 12, 28, 0, 30)),     # dim → lun
                sess(ts(2026, 12, 21, 20, 0), ts(2026, 12, 21, 21, 0))]      # lundi d'avant : dehors
    out = stats.daily(sessions, monday)
    assert [d for d, _ in out] == [date(2026, 12, 22 + i) for i in range(7)]
    assert out[-1] == (date(2026, 12, 28), 1800) and out[-2] == (date(2026, 12, 27), 1800)
    assert sum(v for _, v in out) == 2 * 3600 + 3600


def test_mois_derniers_avec_changement_d_annee():
    now = ts(2027, 2, 10, 12, 0)
    assert stats.month_starts(now, 4) == [date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1),
                                          date(2027, 2, 1)]
    sessions = [sess(ts(2026, 12, 31, 23, 0), ts(2027, 1, 1, 1, 0), 1),      # coupée au 1er janvier
                sess(ts(2026, 11, 30, 23, 30), ts(2026, 12, 1, 0, 30), 2),   # coupée au 1er décembre
                sess(ts(2027, 2, 10, 11, 0), None, 1),                       # en cours
                sess(ts(2026, 10, 15, 20, 0), ts(2026, 10, 15, 22, 0), 1)]   # trop vieux
    assert stats.monthly_games(sessions, now, 4) == [
        (date(2026, 11, 1), {2: 1800}), (date(2026, 12, 1), {2: 1800, 1: 3600}),
        (date(2027, 1, 1), {1: 3600}), (date(2027, 2, 1), {1: 3600})]
    assert stats.monthly(sessions, now, 2) == [(date(2027, 1, 1), 3600), (date(2027, 2, 1), 3600)]


def test_mois_le_1er_et_le_31():
    """Le 1er du mois à minuit passé : le mois courant ne compte que ce jour ; le 31 aussi."""
    first = ts(2027, 3, 1, 0, 30)
    out = stats.monthly([sess(ts(2027, 2, 28, 23, 0), None)], first, 2)
    assert out == [(date(2027, 2, 1), 3600), (date(2027, 3, 1), 1800)]
    assert stats.month_starts(ts(2026, 12, 31, 23, 0), 13)[0] == date(2025, 12, 1)


def test_semaines_du_lundi_au_dimanche():
    out = stats.weekly([sess(ts(2026, 12, 14, 0, 30), ts(2026, 12, 14, 1, 30)),   # lundi
                        sess(ts(2026, 12, 13, 23, 0), ts(2026, 12, 14, 0, 30)),   # dim → lun
                        sess(ts(2026, 12, 20, 9, 0), ts(2026, 12, 20, 10, 0))], NOW, weeks=3)
    assert out == [(date(2026, 11, 30), 0.0), (date(2026, 12, 7), 3600), (date(2026, 12, 14), 3600 + 1800 + 3600)]


def test_top_du_mois():
    sessions = [sess(ts(2026, 11, 30, 23, 0), ts(2026, 12, 1, 1, 0), 1, "Celeste"),   # 1 h en décembre
                sess(ts(2026, 12, 5, 20, 0), ts(2026, 12, 5, 23, 0), 2, ""),
                sess(ts(2026, 12, 6, 20, 0), ts(2026, 12, 6, 21, 0), 2, "Hollow Knight"),
                sess(ts(2026, 12, 10, 20, 0), ts(2026, 12, 10, 21, 0), 2, ""),        # nom vide : gardé
                sess(ts(2026, 11, 10, 20, 0), ts(2026, 11, 10, 23, 0), 3, "Novembre"),
                sess(ts(2026, 12, 20, 17, 30), None, 4, "En cours")]
    top = stats.top_month(sessions, NOW)
    assert [(g["name"], g["seconds"], g["sessions"]) for g in top] == [
        ("Hollow Knight", 5 * 3600, 3), ("Celeste", 3600, 1), ("En cours", 1800, 1)]
    assert len(stats.top_month(sessions, NOW, 2)) == 2
    assert stats.month_label(NOW) == "décembre 2026"


def _ach(name, pct, when=0):
    return {"api": name, "name": name, "pct": pct, "when": when}


def test_succes_les_plus_proches():
    items = [_ach("Facile", 80), _ach("Moyen", 30), _ach("Rare", 8), _ach("Introuvable", 0.4),
             _ach("Obtenu", 20, when=100), _ach("Sans pct", None), _ach("Assez rare", 12)]
    names = [i["name"] for i in stats.closest_achievements(items)]
    assert names == ["Moyen", "Assez rare", "Rare"]                       # rares, les plus courants d'abord
    assert [i["name"] for i in stats.closest_achievements(items, n=1)] == ["Moyen"]
    assert [i["name"] for i in stats.closest_achievements(items, lo=5, hi=10)] == ["Rare"]


def test_succes_proches_repli_hors_fenetre():
    easy = [_ach("A", 90), _ach("B", 70), _ach("C", 0.5)]
    assert [i["name"] for i in stats.closest_achievements(easy)] == ["A", "B"]   # rien de rare : plus courants
    hard = [_ach("D", 0.5), _ach("E", 1.2)]
    assert [i["name"] for i in stats.closest_achievements(hard)] == ["E", "D"]
    assert stats.closest_achievements([_ach("F", 40, when=5)]) == []


def test_repartition_par_jeu():
    sessions = [sess(ts(2026, 12, 19, 23, 0), ts(2026, 12, 20, 1, 0), 1, "A"),       # coupée à minuit
                sess(ts(2026, 12, 20, 10, 0), ts(2026, 12, 20, 10, 30), 2, "B"),
                sess(ts(2026, 12, 20, 17, 0), None, 2, "B")]                         # en cours
    days = stats.daily_games(sessions, NOW, days=2)
    assert days == [(date(2026, 12, 19), {1: 3600}), (date(2026, 12, 20), {1: 3600, 2: 5400})]
    assert stats.daily(sessions, NOW, days=2) == [(date(2026, 12, 19), 3600), (date(2026, 12, 20), 9000)]
    weeks = stats.weekly_games(sessions, NOW, weeks=2)
    assert weeks == [(date(2026, 12, 7), {}), (date(2026, 12, 14), {1: 7200, 2: 5400})]
    legend, bars = stats.group_games(days)
    assert legend == [(1, 7200), (2, 5400)]                       # du plus joué au moins joué
    assert bars == [(date(2026, 12, 19), [(1, 3600)]), (date(2026, 12, 20), [(1, 3600), (2, 5400)])]


def test_petits_jeux_regroupes_en_autres():
    series = [(date(2026, 12, 19), {1: 600, 2: 500, 3: 400}),
              (date(2026, 12, 20), {4: 300, 5: 200, 6: 100, 1: 50})]
    legend, bars = stats.group_games(series, max_games=5)
    assert legend == [(1, 650), (2, 500), (3, 400), (4, 300), (stats.OTHERS, 300)]
    assert bars[1][1] == [(1, 50), (4, 300), (stats.OTHERS, 300)]   # ordre de la légende (1er en bas)
    assert sum(s for _, parts in bars for _, s in parts) == sum(s for _, s in legend)
    legend, _ = stats.group_games(series[:1], max_games=5)          # peu de jeux : pas d'« Autres »
    assert stats.OTHERS not in [a for a, _ in legend]
    legend, _ = stats.group_games(series, max_games=6)              # 6 jeux pour 6 places : tous nommés
    assert len(legend) == 6 and stats.OTHERS not in [a for a, _ in legend]
    assert stats.group_games([(date(2026, 12, 20), {})]) == ([], [(date(2026, 12, 20), [])])


def test_etiquettes_courtes():
    assert stats.short_hours(30) == "" and stats.short_hours(45 * 60) == "45 min"
    assert stats.short_hours(125 * 60) == "2 h 05" and stats.short_hours(12.5 * 3600) == "12 h"


def test_sessions_gardees_dans_steam_db(tmp_path):
    cache = ArtCache(tmp_path / "s.db")
    assert not cache.has_sessions()
    cache.save_session(1, 100.0, 160.0, "")
    cache.save_session(1, 100.0, 220.0, "X")                 # même session prolongée
    cache.save_session(2, 50.0, 80.0, "Y")
    assert cache.sessions() == [{"appid": 2, "started": 50.0, "ended": 80.0, "name": "Y"},
                                {"appid": 1, "started": 100.0, "ended": 220.0, "name": "X"}]
    assert [s["appid"] for s in cache.sessions(since=100)] == [1]
    assert cache.has_sessions()


def _wait(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_session_enregistree_et_onglet_stats(app, monkeypatch, tmp_path):
    steam = app.modules["steam"]
    steam.cache = ArtCache(tmp_path / "steam.db")
    monkeypatch.setattr(steam, "_load_art", lambda appid: None)
    monkeypatch.setattr(steam.web, "playtime", lambda *a: None)
    monkeypatch.setattr(steam.web, "guides", lambda *a: None)
    monkeypatch.setattr(steam.web, "achievements", lambda *a: None)
    now = time.time()
    steam.cache.save_session(9, now - 7200, now - 3600, "Ancien")
    push(app, type="_connected")
    push(app, type="steam", game={"appId": 1, "name": "X", "startedAt": now - 1800})
    assert _wait(lambda: steam.session is not None)
    st = steam.play_stats()
    assert st["known"] and [g["name"] for g in st["top"]][:2] in (["Ancien", "X"], ["X", "Ancien"])
    assert sum(v for _, v in st["daily"]) >= 3600 + 1700
    assert st["last7"] == sum(v for _, v in st["daily"]) and len(st["daily"]) == 7
    assert len(st["weekly_games"]["bars"]) == 8 and len(st["monthly_games"]["bars"]) == 6
    screen = app.screens["steam"]
    screen.show_tab("stats")
    surface = pygame.Surface((800, 480))
    for view in ("jours", "semaines", "mois", "top", "proches"):
        screen.stats_view = view
        screen._last = None
        screen.draw(surface)
    assert {v for _, k, v in screen._zones if k == "stats_view"} == {"jours", "semaines", "mois", "top", "proches"}
    push(app, type="steam")                                          # jeu fermé : session gardée
    assert _wait(lambda: steam.session is None)
    assert [s["name"] for s in steam.cache.sessions()] == ["Ancien", "X"]
    screen.stats_view = "proches"
    steam.last = None                                                # PC éteint, rien d'affiché
    screen._last = None
    screen.draw(surface)                                             # stats seules, sans « proches »
    assert screen.stats_view == "jours"
    assert "proches" not in {v for _, k, v in screen._zones if k == "stats_view"}


def test_tuile_steam_hors_jeu(app, tmp_path):
    steam = app.modules["steam"]
    steam.cache = ArtCache(tmp_path / "steam.db")
    home = app.screens["default"]
    assert "steam" not in [t for t, _ in home._layout_tiles()]           # aucune session connue
    steam.cache.save_session(1, time.time() - 5400, time.time() - 1800, "X")
    steam._stats = None
    assert "steam" in [t for t, _ in home._layout_tiles()]
    state = home._steam_tile_state()
    assert state[0] == "Jeux" and state[1] in ("1 h 00" + chr(10) + "sur 7 jours", "Temps de jeu")
    home._activate("steam")
    screen = app.screens["steam"]
    assert app.manual_screen == "steam" and screen.preview and screen.stats_only


def _no_network(steam, monkeypatch):
    monkeypatch.setattr(steam, "_load_art", lambda appid: None)
    for name in ("playtime", "guides", "achievements"):
        monkeypatch.setattr(steam.web, name, lambda *a: None)


def test_tuile_ouvre_l_apercu_apres_une_session(app, monkeypatch, tmp_path):
    steam = app.modules["steam"]
    steam.cache = ArtCache(tmp_path / "steam.db")
    _no_network(steam, monkeypatch)
    now = time.time()
    steam.cache.save_session(9, now - 7200, now - 3600, "Ancien")
    push(app, type="_connected")
    push(app, type="steam", game={"appId": 1, "name": "X", "startedAt": now - 1800})
    assert _wait(lambda: steam.session is not None)
    steam.screen_art = pygame.Surface((800, 480))                   # habillage du jeu chargé
    steam.accent = (1, 2, 3)
    home, screen = app.screens["default"], app.screens["steam"]
    home._activate("steam")                                         # en jeu : écran du jeu
    assert not screen.preview and not screen.stats_only
    push(app, type="steam")                                         # jeu fermé : last gardé (bilan)
    assert _wait(lambda: steam.session is None)
    assert steam.last is not None and steam.shown is steam.last
    home._activate("steam")                                         # hors jeu : aperçu, même avec last
    assert screen.stats_only and screen._art() is None and screen.accent != (1, 2, 3)
    screen.stats_view = "proches"
    screen._last = None
    screen.draw(pygame.Surface((800, 480)))
    views = {v for _, k, v in screen._zones if k == "stats_view"}
    assert views == {"jours", "semaines", "mois", "top"} and screen.stats_view == "jours"
    assert "tab" not in {k for _, k, _ in screen._zones}             # pas les 7 onglets du jeu
    st = steam.play_stats()
    assert [name for _, _, name in st["daily_games"]["legend"]] in (["Ancien", "X"], ["X", "Ancien"])
    app.screens["steam_recap"]._zones = [(pygame.Rect(0, 0, 10, 10), "shots")]
    app.screens["steam_recap"].handle_touch((5, 5))                 # bilan → captures : écran du jeu
    assert not screen.preview and screen.tab == "captures" and not screen.stats_only


# ---------------------------------------------------------------- Jeux : Steam + League
def _league_rec(gid, start, duration, friend_of=None):
    """Partie LCU stockée (store.upsert_matches) avec son bilan de 2 joueurs."""
    players = [{"riotId": "Moi#EUW", "team": 100, "win": True, "championId": 1, "championName": "A",
                "kda": [1, 2, 3], "cs": 10, "metrics": {"dmg": 1, "gold": 1}, "isSelf": True},
               {"riotId": "Ami#EUW", "team": 100, "win": True, "championId": 2, "championName": "B",
                "kda": [1, 2, 3], "cs": 10, "metrics": {"dmg": 1, "gold": 1}}]
    return {"gameId": gid, "gameCreation": int(start * 1000), "gameMode": "KIWI", "queueId": 2400,
            "queue": "ARAM Chaos", "duration": duration, "win": True, "championId": 1,
            "championName": "A", "kda": [1, 2, 3], "cs": 10, "detail": {"players": players}}


def test_jeux_hors_steam_sans_double_comptage():
    steam = [sess(ts(2026, 12, 20, 10, 0), ts(2026, 12, 20, 11, 0), 1, "Celeste"),
             sess(ts(2026, 12, 20, 12, 0), ts(2026, 12, 20, 13, 0), 77, "league of legends")]  # raccourci Steam
    league = [sess(ts(2026, 12, 20, 12, 5), ts(2026, 12, 20, 12, 35), -1, "League of Legends")]
    merged = stats.merge_sessions(steam, league)
    assert [s["appid"] for s in merged] == [1, -1]
    assert stats.daily_games(merged, NOW, 1) == [(date(2026, 12, 20), {1: 3600, -1: 1800})]
    assert stats.merge_sessions(steam, []) == steam


def test_store_temps_de_jeu_une_ligne_par_partie(tmp_path):
    from store import Store
    st = Store(tmp_path / "m.db")
    st.upsert_matches([_league_rec("1", ts(2026, 12, 20, 20, 0), 1500)])
    st.upsert_matches([_league_rec("1", ts(2026, 12, 20, 20, 0), 1500),          # renvoyée : ignorée
                       _league_rec("2", ts(2026, 12, 1, 20, 0), 0)])              # sans durée : ignorée
    st.upsert_player_games([_league_rec("3", ts(2026, 12, 19, 20, 0), 1200)])    # partie d'un ami
    assert st.play_spans() == [(int(ts(2026, 12, 20, 20, 0) * 1000), 1500)]
    assert st.play_spans(int(ts(2026, 12, 21) * 1000)) == []


def test_stats_jeux_avec_league(app, monkeypatch, tmp_path):
    steam, league = app.modules["steam"], app.modules["league"]
    steam.cache = ArtCache(tmp_path / "steam.db")
    _no_network(steam, monkeypatch)
    now = time.time()
    steam.cache.save_session(9, now - 7200, now - 3600, "Celeste")
    league.store.upsert_matches([_league_rec("10", now - 3 * 86400, 1800),
                                 _league_rec("11", now - 3 * 86400 + 1800, 1200)])
    league.store.upsert_player_games([_league_rec("12", now - 86400, 1500)])     # ami : pas compté
    steam._stats = None
    st = steam.play_stats()
    assert st["sources"] == ["Steam", "League of Legends"]
    assert abs(st["last7"] - (3600 + 3000)) < 5
    names = {name: secs for _, secs, name in st["daily_games"]["legend"]}
    assert set(names) == {"Celeste", "League of Legends"} and names["League of Legends"] == 3000
    assert {g["name"] for g in st["top"]} <= {"Celeste", "League of Legends"}
    assert sum(secs for _, secs, _ in st["monthly_games"]["legend"]) == sum(names.values())
    state = app.screens["default"]._steam_tile_state()
    assert state[0] == "Jeux" and state[1].endswith("sur 7 jours")
    screen = app.screens["steam"]
    steam.open_stats()
    surface = pygame.Surface((800, 480))
    for view in ("jours", "semaines", "mois", "top"):
        screen.stats_view = view
        screen._last = None
        screen.draw(surface)


def test_stats_jeux_league_seul_ouvre_la_tuile(app, tmp_path):
    steam, league = app.modules["steam"], app.modules["league"]
    steam.cache = ArtCache(tmp_path / "steam.db")
    home = app.screens["default"]
    assert "steam" not in [t for t, _ in home._layout_tiles()]
    league.store.upsert_matches([_league_rec("20", time.time() - 7200, 1800)])
    steam._stats = None
    assert "steam" in [t for t, _ in home._layout_tiles()]
    assert home._steam_tile_state()[:2] == ("Jeux", "30 min\nsur 7 jours")
