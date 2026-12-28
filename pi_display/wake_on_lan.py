"""Wake-on-LAN : allumer le PC depuis le Pi (pastille « Allumer le PC » de l'accueil).

Paquet magique = 6 octets 0xFF puis 16 fois la MAC de la carte réseau du PC, envoyé
en UDP broadcast sur le LAN (ports 9 et 7, les deux usuels). Stdlib seule.

``PcWaker`` = état écrit du bouton, sans pygame (testable) :
  idle      → rien d'envoyé (bouton « Allumer le PC » si le PC est déconnecté) ;
  waking    → paquet envoyé, on attend la reconnexion de l'agent (« Allumage… ») ;
  awake     → l'agent s'est reconnecté (« PC allumé », quelques secondes) ;
  no_answer → délai dépassé sans agent (« Pas de réponse », re-toucher = réessayer) ;
  error     → envoi impossible (réseau du Pi coupé…).
Config ``[wake]`` (MAC et broadcast réels dans config.local.toml) ; MAC vide = désactivé.
"""

from __future__ import annotations

import re
import socket
import time
from typing import Callable

DEFAULT_PORTS = (9, 7)
AWAKE_SHOW_SECONDS = 8       # durée d'affichage de « PC allumé » avant « PC connecté »


def parse_mac(mac: str) -> bytes:
    """« AA:BB:CC:DD:EE:FF » (ou séparateurs « - » / « . », ou sans) → 6 octets.
    Lève ValueError si ce n'est pas une MAC."""
    digits = re.sub(r"[:\-.\s]", "", str(mac))
    if not re.fullmatch(r"[0-9A-Fa-f]{12}", digits):
        raise ValueError("adresse MAC invalide")
    return bytes.fromhex(digits)


def magic_packet(mac: str) -> bytes:
    """Paquet magique Wake-on-LAN (102 octets)."""
    return b"\xff" * 6 + parse_mac(mac) * 16


def send_magic_packet(mac: str, broadcast: str = "255.255.255.255",
                      ports: tuple[int, ...] = DEFAULT_PORTS) -> None:
    """Envoie le paquet magique en broadcast UDP sur chaque port (OSError si le
    réseau est inaccessible). Envoi UDP immédiat : pas d'attente réseau."""
    packet = magic_packet(mac)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for port in ports:
            sock.sendto(packet, (broadcast, int(port)))


class PcWaker:
    """Bouton « Allumer le PC » : envoi du paquet + état écrit jusqu'à la reconnexion."""

    def __init__(self, cfg: dict | None = None, *,
                 sender: Callable[..., None] = send_magic_packet,
                 clock: Callable[[], float] = time.monotonic):
        cfg = cfg or {}
        self.mac = str(cfg.get("mac") or "").strip()
        self.broadcast = str(cfg.get("broadcast") or "255.255.255.255")
        self.ports = tuple(int(p) for p in cfg.get("ports", DEFAULT_PORTS))
        self.timeout = float(cfg.get("timeout_seconds", 180))
        try:
            parse_mac(self.mac)
            self.enabled = True
        except ValueError:
            self.enabled = False      # MAC absente ou fausse : pastille simple
        self._send = sender
        self._clock = clock
        self.state = "idle"
        self._since = 0.0

    def wake(self) -> bool:
        """Envoie le paquet magique ; True si parti."""
        if not self.enabled:
            return False
        self._since = self._clock()
        try:
            self._send(self.mac, self.broadcast, self.ports)
        except OSError:
            self.state = "error"
            return False
        self.state = "waking"
        return True

    def update(self, connected: bool) -> str:
        """Fait avancer l'état selon la connexion de l'agent ; renvoie l'état."""
        now = self._clock()
        if connected:
            if self.state == "waking":
                self.state, self._since = "awake", now
            elif self.state == "awake" and now - self._since >= AWAKE_SHOW_SECONDS:
                self.state = "idle"
            elif self.state in ("no_answer", "error"):
                self.state = "idle"
        elif self.state == "waking" and now - self._since >= self.timeout:
            self.state = "no_answer"
        elif self.state == "awake":
            self.state = "idle"       # reperdu aussitôt : on repropose d'allumer
        return self.state

    def can_wake(self, connected: bool) -> bool:
        """La pastille est-elle un bouton ? (PC déconnecté, pas d'allumage en cours)."""
        return self.enabled and not connected and self.state != "waking"

    def label(self, connected: bool) -> tuple[str, str]:
        """(texte, ton) de la pastille ; ton = ok / off / button / busy / warn."""
        state = self.update(connected)
        if connected:
            return ("PC allumé", "ok") if state == "awake" else ("PC connecté", "ok")
        if not self.enabled:
            return ("PC hors ligne", "off")
        if state == "waking":
            return ("Allumage…", "busy")
        if state == "no_answer":
            return ("Pas de réponse", "warn")
        if state == "error":
            return ("Envoi impossible", "warn")
        return ("Allumer le PC", "button")
