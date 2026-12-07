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

from modules.steam.module import SteamModule

__all__ = ["SteamModule"]
