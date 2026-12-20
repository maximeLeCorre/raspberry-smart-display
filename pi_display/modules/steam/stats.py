"""Statistiques Steam (calculs purs, testés) : temps de jeu par jour et par semaine,
top des jeux du mois, succès « les plus proches ».

Les sessions viennent de la table `sessions` de `steam.db` (une ligne par partie :
jeu, début, fin) + la session en cours (fin = maintenant). Jours et semaines en
heure **locale** ; une session à cheval sur minuit est coupée entre les deux jours.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre")
WEEKDAYS = ("lun", "mar", "mer", "jeu", "ven", "sam", "dim")

# Succès « proches » : pas encore obtenus, obtenus par NEAR_MIN à NEAR_MAX % des joueurs
# (sous NEAR_MIN : hors d'atteinte probable ; au-dessus de NEAR_MAX : pas rares).
NEAR_MIN, NEAR_MAX = 2.0, 50.0


def _midnight(d: date) -> float:
    return datetime(d.year, d.month, d.day).timestamp()


def per_day(sessions, now: float) -> dict[date, float]:
    """Secondes jouées par jour local ; `sessions` = [{started, ended}] (ended None = en cours)."""
    out: dict[date, float] = {}
    for s in sessions:
        start, end = float(s["started"]), min(float(s["ended"] or now), now)
        while start < end:
            day = datetime.fromtimestamp(start).date()
            cut = min(end, _midnight(day + timedelta(days=1)))
            out[day] = out.get(day, 0.0) + cut - start
            start = cut
    return out


def daily(sessions, now: float, days: int = 14) -> list[tuple[date, float]]:
    """Les `days` derniers jours (aujourd'hui en dernier), jours sans jeu à 0."""
    totals = per_day(sessions, now)
    today = datetime.fromtimestamp(now).date()
    return [(d, totals.get(d, 0.0)) for d in (today - timedelta(days=i) for i in range(days - 1, -1, -1))]


def weekly(sessions, now: float, weeks: int = 8) -> list[tuple[date, float]]:
    """Les `weeks` dernières semaines (lundi de chaque semaine, la courante en dernier)."""
    monday = datetime.fromtimestamp(now).date()
    monday -= timedelta(days=monday.weekday())
    starts = [monday - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    out = {m: 0.0 for m in starts}
    for day, secs in per_day(sessions, now).items():
        m = day - timedelta(days=day.weekday())
        if m in out:
            out[m] += secs
    return [(m, out[m]) for m in starts]


def month_start(now: float) -> float:
    d = datetime.fromtimestamp(now)
    return datetime(d.year, d.month, 1).timestamp()


def month_label(now: float) -> str:
    d = datetime.fromtimestamp(now)
    return f"{MONTHS[d.month - 1]} {d.year}"


def top_month(sessions, now: float, n: int | None = 5) -> list[dict]:
    """Jeux les plus joués depuis le 1er du mois : [{appid, name, seconds, sessions}],
    du plus joué au moins joué (`n` None = tous). Nom = le plus récent non vide connu pour le jeu."""
    since = month_start(now)
    games: dict[int, dict] = {}
    for s in sorted(sessions, key=lambda s: s["started"]):
        start, end = max(float(s["started"]), since), min(float(s["ended"] or now), now)
        if end <= start:
            continue
        g = games.setdefault(int(s["appid"]), {"appid": int(s["appid"]), "name": "",
                                               "seconds": 0.0, "sessions": 0})
        g["seconds"] += end - start
        g["sessions"] += 1
        if s.get("name"):
            g["name"] = s["name"]
    return sorted(games.values(), key=lambda g: (-g["seconds"], g["appid"]))[:n]


def closest_achievements(items: list[dict], n: int = 6, lo: float = NEAR_MIN,
                         hi: float = NEAR_MAX) -> list[dict]:
    """Succès non obtenus, rares mais atteignables : obtenus par `lo` à `hi` % des joueurs,
    les plus courants d'abord (les plus « proches »). Fenêtre vide (jeu facile ou très
    dur) → les non obtenus d'au moins `lo` %, sinon les moins rares de tous."""
    todo = [i for i in items if not i["when"] and i["pct"] is not None]
    for pool in ([i for i in todo if lo <= i["pct"] <= hi], [i for i in todo if i["pct"] >= lo], todo):
        if pool:
            return sorted(pool, key=lambda i: (-i["pct"], i["name"].lower()))[:n]
    return []


def short_hours(seconds: float) -> str:
    """Étiquette de barre courte : « 2 h 05 », « 45 min », « 12 h » (≥ 10 h), « » si nul."""
    minutes = int(seconds // 60)
    if minutes <= 0:
        return ""
    if minutes < 60:
        return f"{minutes} min"
    if minutes >= 600:
        return f"{minutes // 60} h"
    return f"{minutes // 60} h {minutes % 60:02d}"
