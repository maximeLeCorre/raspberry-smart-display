"""API télécommande : long polling, jeton, actions vérifiées par le module League."""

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
from remote_api import RemoteState
from store import Store

TOKEN = "jeton-test"
READY = {"state": "readycheck", "remaining": 9, "response": "None"}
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


def test_state_wait_returns_on_change():
    state = RemoteState()
    state.publish({"screen": "default"})
    threading.Timer(0.1, state.publish, args=({"screen": "queue"},)).start()
    start = time.monotonic()
    version, snap = state.wait(1, timeout=5)
    assert snap == {"screen": "queue"} and version == 2
    assert time.monotonic() - start < 1
    state.publish({"screen": "queue"})        # identique : pas de nouvelle version
    assert state.version == 2


def test_jeton_requis(app):
    assert call(app, "GET", "/state", token="faux")[0] == 401
    assert call(app, "GET", "/state", token="")[0] == 401


def test_long_polling_ready_check_puis_accepter(app):
    push(app, type="_connected")
    time.sleep(0.1)
    status, state = call(app, "GET", "/state?wait=0")
    assert status == 200 and state["agent"] and state["screen"] == "default"
    assert abs(state["t"] - time.time()) < 5          # horodatage de la version

    def later():
        time.sleep(0.2)
        push(app, type="set_screen", screen="queue")
        push(app, type="data", screen="queue", payload=READY)
    threading.Thread(target=later).start()
    start = time.monotonic()
    status, state = call(app, "GET", f"/state?v={state['v']}&wait=5")
    assert time.monotonic() - start < 1.5      # réveillé par le changement, pas le délai
    assert state["screen"] == "queue" and state["queue"]["state"] == "readycheck"

    assert call(app, "POST", "/action", {"action": "accept"}) == (200, {"ok": True})
    assert {"type": "lcu_action", "action": "accept"} in app.sent


def test_actions_refusees_si_etat_perime(app):
    assert call(app, "POST", "/action", {"action": "accept"})[0] == 503   # PC absent
    push(app, type="_connected")
    time.sleep(0.1)
    assert call(app, "POST", "/action", {"action": "accept"})[0] == 409   # pas de ready-check
    assert call(app, "POST", "/action", {"action": "danse"})[0] == 400


def test_banc_aram(app):
    push(app, type="_connected")
    push(app, type="set_screen", screen="champselect")
    push(app, type="data", screen="champselect", payload=CHAMPSELECT)
    time.sleep(0.1)
    state = call(app, "GET", "/state?wait=0")[1]
    assert state["champselect"]["me"]["championName"] == "Annie"
    assert state["champselect"]["bench"] == CHAMPSELECT["bench"]

    assert call(app, "POST", "/action", {"action": "swap", "championId": 99})[0] == 409
    assert call(app, "POST", "/action", {"action": "swap", "championId": 22})[0] == 200
    assert {"type": "lcu_action", "action": "swap", "championId": 22} in app.sent
    assert call(app, "POST", "/action", {"action": "reroll"})[0] == 200


def test_icone_de_champion(app, monkeypatch):
    import io
    import pygame
    big = pygame.Surface((120, 120))
    big.fill((200, 170, 110))
    buf = io.BytesIO()
    pygame.image.save(big, buf, "x.png")
    monkeypatch.setattr(league_module, "icon_bytes",
                        lambda cid, cache: buf.getvalue() if cid == 22 else None)
    url = f"http://127.0.0.1:{app.remote.port}/asset/league/icon/22"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        data = resp.read()
        assert resp.headers["Content-Type"] == "image/jpeg"
        assert "max-age" in resp.headers["Cache-Control"]
    small = pygame.image.load(io.BytesIO(data), "x.jpg")
    assert small.get_size() == (league_module.REMOTE_ICON_SIZE,) * 2   # réduite pour la montre
    assert call(app, "GET", "/asset/league/icon/99")[0] == 404
    assert call(app, "GET", "/asset/league/icon/abc")[0] == 404
    assert call(app, "GET", "/asset/inconnu/icon/22")[0] == 404
    assert call(app, "GET", "/asset/league/icon/22", token="faux")[0] == 401


def test_enregistrement_push(app):
    assert call(app, "POST", "/push/register", {"token": "zz"})[0] == 400
    assert call(app, "POST", "/push/register", {"token": "ab" * 32}) == (200, {"ok": True})
    assert "ab" * 32 in app.push.tokens()
    assert call(app, "POST", "/push/register", {"token": "ab" * 32}, token="faux")[0] == 401


def test_notification_ready_check(app, monkeypatch):
    sent = []
    monkeypatch.setattr(app.push, "notify", lambda aps, **kw: sent.append((aps, kw)))
    push(app, type="_connected")
    push(app, type="set_screen", screen="queue")
    push(app, type="data", screen="queue", payload=READY)
    time.sleep(0.1)
    league = app.modules["league"]
    league.tick()
    league.tick()                                     # une seule par ready-check
    assert len(sent) == 1
    aps, kw = sent[0]
    assert aps["category"] == "READY_CHECK" and kw["collapse_id"] == "readycheck"
    assert kw["ttl"] == READY["remaining"]


def test_choix_de_depart(app, monkeypatch):
    sent = []
    monkeypatch.setattr(app.push, "notify", lambda aps, **kw: sent.append(aps))
    push(app, type="_connected")
    push(app, type="set_screen", screen="champselect")
    push(app, type="data", screen="champselect", payload=CHAMPSELECT)
    time.sleep(0.1)
    assert call(app, "GET", "/state?wait=0")[1]["champselect"]["choices"][0]["championId"] == 233
    assert call(app, "POST", "/action", {"action": "pick", "championId": 22})[0] == 409
    assert call(app, "POST", "/action", {"action": "pick", "championId": 233})[0] == 200
    assert {"type": "lcu_action", "action": "pick", "championId": 233} in app.sent
    app.modules["league"].tick()
    app.modules["league"].tick()
    assert [a["category"] for a in sent] == ["CHAMP_CHOICE"]
    assert sent[0]["alert"]["body"] == "Briar"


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


def test_accueil_lobby_et_jouer(app):
    push(app, type="_connected")
    time.sleep(0.1)
    assert call(app, "POST", "/action", {"action": "start_queue"})[0] == 409   # pas de lobby
    assert call(app, "POST", "/action", {"action": "play"})[0] == 200
    assert any(m.get("action") == "play" for m in app.sent)
    lob = {"queueName": "ARAM : Chaos", "members": [{"name": "Moi", "isLeader": True, "isSelf": True}],
           "invites": [], "isLeader": True, "canStart": True}
    push(app, type="data", screen="default", payload={"lobby": lob})
    push(app, type="data", screen="default", payload={"playStatus": "Lobby prêt", "playBusy": False})
    time.sleep(0.1)
    home = call(app, "GET", "/state?wait=0")[1]["home"]
    assert home["lobby"] == {**lob, "friends": []} and home["playStatus"] == "Lobby prêt"   # fusionnés
    assert call(app, "POST", "/action", {"action": "start_queue"})[0] == 200
    assert {"type": "lcu_action", "action": "start_queue"} in app.sent


def test_invitation_notifiee_et_acceptee(app, monkeypatch):
    sent = []
    monkeypatch.setattr(app.push, "notify", lambda aps, **kw: sent.append((aps, kw)))
    push(app, type="_connected")
    push(app, type="data", screen="default",
         payload={"lobby": None, "invitation": {"id": "abc", "from": "Ami", "queueName": "ARAM"}})
    time.sleep(0.1)
    league = app.modules["league"]
    league.tick()
    league.tick()
    assert len(sent) == 1 and sent[0][0]["category"] == "LOBBY_INVITE"
    assert sent[0][1]["extra"] == {"invitationId": "abc"}
    assert call(app, "GET", "/state?wait=0")[1]["home"]["invitation"]["from"] == "Ami"
    assert call(app, "POST", "/action", {"action": "invite_accept", "invitationId": "zzz"})[0] == 409
    assert call(app, "POST", "/action", {"action": "invite_accept", "invitationId": "abc"})[0] == 200
    assert {"type": "lcu_action", "action": "invite_accept", "invitationId": "abc"} in app.sent


def test_inviter_ami_par_defaut_en_tete(app):
    app.modules["league"].settings.invites = ["Ami#EUW"]
    push(app, type="_connected")
    lob = {"members": [], "invites": [], "isLeader": True, "canStart": True,
           "friends": [{"name": "Bob", "riotId": "Bob#EUW", "summonerId": 6, "status": "en ligne"},
                       {"name": "Ami", "riotId": "Ami#EUW", "summonerId": 9,
                        "status": "absent"}]}
    push(app, type="data", screen="default", payload={"lobby": lob})
    time.sleep(0.1)
    friends = call(app, "GET", "/state?wait=0")[1]["home"]["lobby"]["friends"]
    assert [(f["name"], f["isDefault"]) for f in friends] == [("Ami", True), ("Bob", False)]
    assert call(app, "POST", "/action", {"action": "invite", "summonerId": 1})[0] == 409
    assert call(app, "POST", "/action", {"action": "invite", "summonerId": 9})[0] == 200
    assert {"type": "lcu_action", "action": "invite", "summonerId": 9} in app.sent


def test_notif_arrivee_dans_le_lobby_et_message(app, monkeypatch):
    sent = []
    extras = []
    monkeypatch.setattr(app.push, "notify", lambda aps, **kw: sent.append(aps) or extras.append(kw.get("extra")))
    league = app.modules["league"]
    push(app, type="_connected")
    me = {"name": "Moi", "isLeader": True, "isSelf": True}
    lob = {"queueName": "ARAM", "members": [me], "invites": [], "friends": []}
    push(app, type="data", screen="default", payload={"lobby": lob})
    time.sleep(0.1)
    league.tick()                                    # création du lobby : rien
    push(app, type="data", screen="default",
         payload={"lobby": {**lob, "members": [me, {"name": "Ami", "isSelf": False}]},
                  "chat": {"id": "m1", "from": "Ami", "body": "on joue ?", "conv": "ami@pvp"}})
    time.sleep(0.1)
    league.tick()
    league.tick()
    assert [a["category"] for a in sent] == ["LOBBY_JOIN", "CHAT_MESSAGE"]
    assert sent[0]["alert"]["title"] == "Ami a rejoint ton lobby"
    assert sent[1]["alert"] == {"title": "Message de Ami", "body": "on joue ?"}
    assert extras[1] == {"conversationId": "ami@pvp", "from": "Ami"}     # pour répondre


def test_reponse_a_un_message(app):
    push(app, type="_connected")
    time.sleep(0.1)
    reply = {"action": "chat_reply", "conversationId": "ami@pvp", "body": " J'arrive ! "}
    assert call(app, "POST", "/action", reply)[0] == 409                  # client fermé
    push(app, type="data", screen="default", payload={"client": True})
    time.sleep(0.1)
    assert call(app, "POST", "/action", {**reply, "body": "  "})[0] == 400
    assert call(app, "POST", "/action", reply)[0] == 200
    assert {"type": "lcu_action", "action": "chat_reply", "conversationId": "ami@pvp",
            "body": "J'arrive !"} in app.sent


def test_fermer_lobby_et_client_verifies(app):
    push(app, type="_connected")
    time.sleep(0.1)
    assert call(app, "POST", "/action", {"action": "leave_lobby"})[0] == 409    # pas de lobby
    assert call(app, "POST", "/action", {"action": "quit_client"})[0] == 409    # client fermé
    push(app, type="data", screen="default",
         payload={"client": True, "lobby": {"members": [], "friends": []}})
    time.sleep(0.1)
    assert call(app, "POST", "/action", {"action": "leave_lobby"})[0] == 200
    assert call(app, "POST", "/action", {"action": "quit_client"})[0] == 200
    push(app, type="set_screen", screen="lol")                                 # en partie : jamais
    time.sleep(0.1)
    assert call(app, "POST", "/action", {"action": "quit_client"})[0] == 409


def test_dernier_kill_expose_en_partie(app):
    push(app, type="_connected")
    push(app, type="set_screen", screen="lol")
    push(app, type="data", screen="lol", payload={"players": [], "myKill": {"id": 7, "streak": 4}})
    time.sleep(0.1)
    assert call(app, "GET", "/state?wait=0")[1]["game"] == {"kill": {"id": 7, "streak": 4}}


def test_sons_des_kills(app, tmp_path, monkeypatch):
    (tmp_path / "kill1.mp3").write_bytes(b"ID3-son-1")
    (tmp_path / "notes.txt").write_text("pas un son")
    monkeypatch.setattr(league_module, "SOUNDS_DIR", tmp_path)
    status, sounds = call(app, "GET", "/asset/league/sounds")
    assert status == 200 and list(sounds) == ["kill1"] and sounds["kill1"]["ext"] == "mp3"
    url = f"http://127.0.0.1:{app.remote.port}/asset/league/sound/kill1"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.read() == b"ID3-son-1" and resp.headers["Content-Type"] == "audio/mpeg"
    assert call(app, "GET", "/asset/league/sound/notes")[0] == 404
    assert call(app, "GET", "/asset/league/sound/..%2Fapp")[0] == 404


def test_honneurs_et_retour_au_lobby(app):
    push(app, type="_connected")
    time.sleep(0.1)
    assert call(app, "POST", "/action", {"action": "play_again"})[0] == 409     # pas en fin de partie
    honor = {"gameId": 42, "votesLeft": 1,
             "allies": [{"puuid": "a1", "name": "Ami", "championId": 103, "honored": True},
                        {"puuid": "a2", "name": "Bob", "championId": 110, "honored": False}],
             "opponents": []}
    push(app, type="set_screen", screen="postgame")
    push(app, type="data", screen="postgame", payload={"phase": "EndOfGame", "honor": honor})
    time.sleep(0.1)
    assert call(app, "GET", "/state?wait=0")[1]["postgame"]["honor"]["votesLeft"] == 1
    assert app.screens["postgame"].data.get("honor") is None       # bilan du Pi non écrasé
    assert call(app, "POST", "/action", {"action": "honor", "puuid": "a1"})[0] == 409   # déjà honoré
    assert call(app, "POST", "/action", {"action": "honor", "puuid": "a2"})[0] == 200
    assert call(app, "POST", "/action", {"action": "play_again"})[0] == 200
    assert {"type": "lcu_action", "action": "honor", "puuid": "a2"} in app.sent
    assert {"type": "lcu_action", "action": "play_again"} in app.sent


FRIENDS = [{"name": "Ami", "riotId": "Ami#EUW", "summonerId": 9, "pid": "ami@pvp", "availability": "chat",
            "gameStatus": "inGame", "gameMode": "KIWI", "since": 1700000000},
           {"name": "Zoé", "riotId": "Zoé#EUW", "summonerId": 5, "pid": "zoe@pvp", "availability": "away",
            "gameStatus": "outOfGame", "gameMode": "", "since": 0},
           {"name": "Tel", "riotId": "Tel#EUW", "summonerId": 7, "pid": "t@pvp", "availability": "mobile",
            "gameStatus": "", "gameMode": "", "since": 0},
           {"name": "Bob", "riotId": "Bob#EUW", "summonerId": 8, "pid": "b@pvp", "availability": "offline",
            "gameStatus": "", "gameMode": "", "since": 0}]


def test_amis_etat_ecrit_et_suivi(app, monkeypatch):
    sent = []
    monkeypatch.setattr(app.push, "notify", lambda aps, **kw: sent.append((aps, kw)))
    league = app.modules["league"]
    push(app, type="_connected")
    assert call(app, "POST", "/action", {"action": "set_follow", "riotId": "pas-un-id"})[0] == 400
    assert call(app, "POST", "/action", {"action": "set_follow", "riotId": "Ami#EUW",
                                         "online": True, "leave": True})[0] == 200
    push(app, type="data", screen="default", payload={"friendList": FRIENDS})
    time.sleep(0.1)
    league.tick()                                    # 1er relevé : aucune notification
    state = call(app, "GET", "/state?wait=0")[1]
    friends = state["home"]["friends"]
    assert [(f["name"], f["state"], f["followed"]) for f in friends] == [
        ("Zoé", "absent", False), ("Ami", "en partie", True), ("Tel", "sur mobile", False)]
    assert friends[1]["mode"] == "ARAM Chaos"
    assert state["settings"]["follows"] == [{"riotId": "Ami#EUW", "online": True, "leave": True,
                                             "enter": False}]
    # L'ami sort de partie → « a fini sa partie », avec son Riot ID (Jouer ensemble).
    out = [{**FRIENDS[0], "gameStatus": "outOfGame"}] + FRIENDS[1:]
    push(app, type="data", screen="default", payload={"friendList": out})
    time.sleep(0.1)
    league.tick()
    league.tick()
    assert [(a["alert"]["title"], a["category"]) for a, _ in sent] == [("Ami a fini sa partie", "FRIEND_FREE")]
    assert sent[0][1]["extra"] == {"riotId": "Ami#EUW"}
    assert call(app, "POST", "/action", {"action": "set_follow", "riotId": "Ami#EUW"})[0] == 200
    assert call(app, "GET", "/state?wait=0")[1]["settings"]["follows"] == []      # tout faux = retiré


def test_bouton_jouer_configurable(app):
    push(app, type="_connected")
    time.sleep(0.1)
    assert call(app, "POST", "/action", {"action": "set_play", "queueId": 999, "invites": []})[0] == 400
    assert call(app, "POST", "/action", {"action": "set_play", "queueId": 450,
                                         "invites": ["Ami#EUW", "Zoé#EUW"]})[0] == 200
    state = call(app, "GET", "/state?wait=0")[1]
    assert state["home"]["playQueue"] == "ARAM" and state["home"]["playInvite"] == "Ami, Zoé"
    assert call(app, "POST", "/action", {"action": "play"})[0] == 200
    assert {"type": "lcu_action", "action": "play", "queueId": 450,
            "invite": ["Ami#EUW", "Zoé#EUW"]} in app.sent
    # « Jouer ensemble » (notification) : un seul ami, même file.
    assert call(app, "POST", "/action", {"action": "play", "invite": ["Bob#EUW"]})[0] == 200
    assert app.sent[-1]["invite"] == ["Bob#EUW"]
    assert call(app, "POST", "/action", {"action": "play", "invite": "Bob"})[0] == 400


def test_recompenses_et_reconnexion(app):
    rewards = {"grants": [{"grantId": "g1", "rewardGroupId": "rg", "max": 1,
                           "options": [{"id": "r1", "title": "750 essences bleues", "details": ""},
                                       {"id": "r2", "title": "Capsule", "details": ""}]}],
               "events": []}
    push(app, type="_connected")
    push(app, type="data", screen="default", payload={"client": True, "rewards": rewards,
                                                       "reconnect": False})
    time.sleep(0.1)
    assert call(app, "GET", "/state?wait=0")[1]["home"]["rewards"] == rewards
    assert call(app, "POST", "/action", {"action": "reward_claim", "grantId": "zz",
                                         "selections": ["r1"]})[0] == 409
    assert call(app, "POST", "/action", {"action": "reward_claim", "grantId": "g1",
                                         "selections": ["r1", "r2"]})[0] == 400   # 1 choix max
    assert call(app, "POST", "/action", {"action": "reward_claim", "grantId": "g1",
                                         "selections": ["r2"]})[0] == 200
    assert {"type": "lcu_action", "action": "reward_claim", "grantId": "g1",
            "selections": ["r2"]} in app.sent
    assert call(app, "POST", "/action", {"action": "reconnect"})[0] == 409
    push(app, type="data", screen="default", payload={"reconnect": True})
    time.sleep(0.1)
    assert call(app, "POST", "/action", {"action": "reconnect"})[0] == 200


def test_partie_resume_et_mort(app):
    lol = {"game_time": 600, "game_mode": "KIWI", "scores": {"order": 12, "chaos": 9},
           "self": {"gold": 2473}, "myKill": {"id": 3, "streak": 1},
           "players": [{"name": "Moi", "isSelf": True, "team": "ORDER", "champion": "Jinx",
                        "championId": 222, "level": 11, "k": 7, "d": 2, "a": 9,
                        "isDead": True, "respawn": 12, "items": []}]}
    push(app, type="_connected")
    push(app, type="set_screen", screen="lol")
    push(app, type="data", screen="lol", payload=lol)
    time.sleep(0.1)
    game = call(app, "GET", "/state?wait=0")[1]["game"]
    assert game["kda"] == [7, 2, 9] and game["kills"] == [12, 9] and game["level"] == 11
    assert game["dead"] and game["gold"] == 2450
    assert abs(game["respawnAt"] - (time.time() + 12)) < 3
    assert abs(game["startedAt"] - (time.time() - 600)) < 3
    # Relevé suivant (1 s plus tard) : mêmes échéances → pas de nouvelle version.
    v = call(app, "GET", "/state?wait=0")[1]["v"]
    push(app, type="data", screen="lol", payload={**lol, "game_time": 601,
                                                  "players": [{**lol["players"][0], "respawn": 11}]})
    time.sleep(0.1)
    assert call(app, "GET", "/state?wait=0")[1]["v"] == v
    # Fin de partie : résultat tiré du dernier relevé (store pas encore synchronisé).
    push(app, type="data", screen="lol", payload={**lol, "result": "Win"})
    push(app, type="set_screen", screen="postgame")
    time.sleep(0.1)
    result = call(app, "GET", "/state?wait=0")[1]["postgame"]["result"]
    assert result["win"] is True and result["kda"] == [7, 2, 9] and result["mode"] == "ARAM Chaos"


def test_reglages_possibles_pc_eteint(app):
    # Agent absent : les réglages (gardés sur le Pi) passent, les actions du client non.
    assert call(app, "POST", "/action", {"action": "set_play", "queueId": 450, "invites": []})[0] == 200
    assert call(app, "POST", "/action", {"action": "play"})[0] == 503


def test_liste_complete_des_amis_gardee_pc_eteint(app):
    push(app, type="_connected")
    push(app, type="data", screen="default", payload={"friendList": FRIENDS})
    time.sleep(0.1)
    app.modules["league"].tick()
    assert "Bob" not in [f["name"] for f in call(app, "GET", "/state?wait=0")[1]["home"]["friends"]]
    push(app, type="_disconnected")                   # PC éteint : la liste reste servie
    time.sleep(0.1)
    names = [f["name"] for f in call(app, "GET", "/asset/league/friends")[1]["friends"]]
    assert names == ["Ami", "Bob", "Tel", "Zoé"]
    assert call(app, "POST", "/action", {"action": "set_follow", "riotId": "Bob#EUW",
                                         "online": True})[0] == 200
