"""Wake-on-LAN : paquet magique, états écrits de la pastille « Allumer le PC »."""

from __future__ import annotations

import socket

import pytest

import wake_on_lan
from wake_on_lan import AWAKE_SHOW_SECONDS, PcWaker, magic_packet, parse_mac, send_magic_packet

MAC = "AA:BB:CC:DD:EE:0F"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(cfg=None, fail=False):
    sent, clock = [], Clock()

    def sender(mac, broadcast, ports):
        if fail:
            raise OSError("réseau inaccessible")
        sent.append((mac, broadcast, ports))

    cfg = {"mac": MAC, "timeout_seconds": 60} if cfg is None else cfg
    return PcWaker(cfg, sender=sender, clock=clock), sent, clock


# ------------------------------------------------------------------- paquet
@pytest.mark.parametrize("mac", ["AA:BB:CC:DD:EE:0F", "aa-bb-cc-dd-ee-0f", "aabb.ccdd.ee0f",
                                 "AABBCCDDEE0F"])
def test_parse_mac_formats(mac):
    assert parse_mac(mac) == bytes([0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0x0F])


@pytest.mark.parametrize("mac", ["", "AA:BB:CC:DD:EE", "GG:BB:CC:DD:EE:0F", "AA:BB:CC:DD:EE:0F:11"])
def test_parse_mac_invalide(mac):
    with pytest.raises(ValueError):
        parse_mac(mac)


def test_magic_packet():
    p = magic_packet(MAC)
    assert len(p) == 102
    assert p[:6] == b"\xff" * 6
    assert p[6:] == parse_mac(MAC) * 16


def test_envoi_broadcast_sur_chaque_port(monkeypatch):
    calls = []

    class FakeSock:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def setsockopt(self, level, opt, value):
            calls.append(("opt", opt, value))

        def sendto(self, data, addr):
            calls.append(("send", data, addr))

    monkeypatch.setattr(wake_on_lan.socket, "socket", FakeSock)
    send_magic_packet(MAC, "192.168.1.255", (9, 7))
    assert ("opt", socket.SO_BROADCAST, 1) in calls
    sends = [c for c in calls if c[0] == "send"]
    assert [c[2] for c in sends] == [("192.168.1.255", 9), ("192.168.1.255", 7)]
    assert all(c[1] == magic_packet(MAC) for c in sends)


# ------------------------------------------------------------------- états
def test_sans_mac_pastille_simple():
    w, sent, _ = make({"mac": ""})
    assert not w.enabled
    assert w.label(False) == ("PC hors ligne", "off")
    assert not w.can_wake(False)
    assert w.wake() is False and sent == []


def test_mac_fausse_desactive():
    w, _, _ = make({"mac": "pas une mac"})
    assert not w.enabled


def test_pc_connecte():
    w, _, _ = make()
    assert w.label(True) == ("PC connecté", "ok")
    assert not w.can_wake(True)


def test_allumage_puis_reconnexion():
    w, sent, clock = make()
    assert w.label(False) == ("Allumer le PC", "button")
    assert w.can_wake(False)
    assert w.wake() is True
    assert sent == [(MAC, "255.255.255.255", (9, 7))]
    assert w.label(False) == ("Allumage…", "busy")
    assert not w.can_wake(False)                     # pas de rafale de paquets
    clock.t += 30
    assert w.label(False) == ("Allumage…", "busy")
    assert w.label(True) == ("PC allumé", "ok")      # l'agent s'est reconnecté
    clock.t += AWAKE_SHOW_SECONDS
    assert w.label(True) == ("PC connecté", "ok")


def test_pas_de_reponse_puis_reessai():
    w, sent, clock = make()
    w.wake()
    clock.t += 60
    assert w.label(False) == ("Pas de réponse", "warn")
    assert w.can_wake(False)
    w.wake()
    assert len(sent) == 2
    assert w.label(False) == ("Allumage…", "busy")


def test_envoi_impossible():
    w, _, _ = make(fail=True)
    assert w.wake() is False
    assert w.label(False) == ("Envoi impossible", "warn")
    assert w.can_wake(False)
    assert w.label(True) == ("PC connecté", "ok")    # connecté : l'erreur s'efface


def test_config_broadcast_et_ports():
    w, sent, _ = make({"mac": MAC, "broadcast": "192.168.1.255", "ports": [9]})
    w.wake()
    assert sent == [(MAC, "192.168.1.255", (9,))]
