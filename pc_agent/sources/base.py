"""Classe de base d'une Source : la moitié « agent » d'un module.

Une Source sait détecter si son jeu/domaine est actif et produire l'écran +
les données à afficher. Elle répond aussi aux requêtes du Pi (infos, images).

Pour ajouter un jeu : créer une Source dans `sources/<nom>.py` et l'enregistrer
dans `sources/__init__.py`.
"""

from __future__ import annotations


class Source:
    name = "base"   # doit correspondre au nom du module côté Pi

    def __init__(self, config: dict):
        self.config = config

    def poll(self) -> tuple[str, dict | None] | None:
        """Renvoie (nom_écran, payload) à afficher, ou None si inactif.

        payload peut être None (basculer sur l'écran sans données ce tick).
        """
        return None

    def side_message(self) -> dict | None:
        """Message annexe envoyé au Pi à chaque tour **s'il a changé**, quel que soit
        l'écran affiché (ex. jeu Steam en cours + perfs, qui habillent l'accueil)."""
        return None

    def start(self, wake) -> None:
        """Démarre une écoute temps réel facultative : appeler `wake()` à chaque
        changement réveille la boucle de l'agent (sinon : rythme `update_interval`)."""

    def handle_request(self, message: dict, sender) -> bool:
        """Traite une requête du Pi (infos joueur, icône, splash...).
        Renvoie True si le message a été pris en charge."""
        return False
