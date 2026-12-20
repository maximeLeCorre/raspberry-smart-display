"""Accueil côté agent : rien à pousser au menu, actions montre-League retirées."""

from __future__ import annotations

import lobby
from sources.league import LeagueSource


class FakeLcu:
    def __init__(self, phase="Lobby"):
        self.phase = phase
        self.posted, self.deleted = [], []

    def gameflow_phase(self):
        return self.phase

    def get_json(self, path, **_kw):
        if path.startswith("/lol-game-queues/v1/queues/"):
            return {"description": "ARAM : Chaos"}
        return None

    def post(self, path, payload=None):
        self.posted.append(path)
        return True

    def delete(self, path):
        self.deleted.append(path)
        return True


def test_menu_puis_client_ferme():
    src = LeagueSource({})
    src.lcu = FakeLcu("Lobby")
    assert src.poll() == ("default", None)          # accueil gardé, aucune donnée
    src.lcu.phase = "EndOfGame"
    assert src.poll() == ("postgame", None)         # le bilan vient du store du Pi
    src.lcu.phase = None
    assert src.poll() is None


def test_actions_de_l_ecran_seulement():
    src = LeagueSource({})
    src.lcu = FakeLcu()
    src.handle_request({"type": "lcu_action", "action": "accept"}, None)
    for action in ("decline", "start_queue", "cancel_queue", "leave_lobby", "quit_client",
                   "invite", "invite_accept", "honor", "chat_reply", "reward_claim_all"):
        src.handle_request({"type": "lcu_action", "action": action}, None)
    assert src.lcu.posted == ["/lol-matchmaking/v1/ready-check/accept"] and not src.lcu.deleted


def test_nom_de_la_file():
    assert lobby.queue_name(FakeLcu(), 2400) == "ARAM : Chaos"
