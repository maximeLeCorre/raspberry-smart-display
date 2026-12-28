"""Statistiques des jeux (Steam + jeux hors Steam des autres modules, ex. League ;
calculs purs, testés) : temps de jeu sur les 7 derniers jours
glissants, par semaine et par mois (répartis par jeu), top des jeux du mois, succès
« les plus proches ».

Les sessions viennent de la table `sessions` de `steam.db` (une ligne par partie :
jeu, début, fin) + la session en cours (fin = maintenant). Jours, semaines et mois en
heure **locale** ; une session à cheval sur minuit est coupée entre les deux jours.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

MONTHS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre")
MONTHS_SHORT = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.",
                "nov.", "déc.")
WEEKDAYS = ("lun", "mar", "mer", "jeu", "ven", "sam", "dim")

# Succès « proches » : pas encore obtenus, obtenus par NEAR_MIN à NEAR_MAX % des joueurs
# (sous NEAR_MIN : hors d'atteinte probable ; au-dessus de NEAR_MAX : pas rares).
NEAR_MIN, NEAR_MAX = 2.0, 50.0

# Histogrammes par jeu : au plus MAX_GAMES morceaux (au-delà, les plus petits jeux
# sont regroupés sous OTHERS = « Autres »).
MAX_GAMES = 5
OTHERS = 0


def merge_sessions(steam, others) -> list[dict]:
    """Sessions Steam + parties hors Steam (`Module.play_sessions`, appid < 0). Un jeu compté
    des deux côtés (même nom, ex. raccourci Steam vers League) ne garde que la source hors
    Steam, plus fiable (durées exactes) : pas de double comptage."""
    names = {(o.get("name") or "").casefold() for o in others} - {""}
    return [s for s in steam if (s.get("name") or "").casefold() not in names] + list(others)


def _midnight(d: date) -> float:
    return datetime(d.year, d.month, d.day).timestamp()


def per_day_games(sessions, now: float) -> dict[date, dict[int, float]]:
    """Secondes jouées par jour local et par jeu ; `sessions` = [{appid, started, ended}]
    (ended None = en cours)."""
    out: dict[date, dict[int, float]] = {}
    for s in sessions:
        appid = int(s.get("appid") or 0)
        start, end = float(s["started"]), min(float(s["ended"] or now), now)
        while start < end:
            day = datetime.fromtimestamp(start).date()
            cut = min(end, _midnight(day + timedelta(days=1)))
            games = out.setdefault(day, {})
            games[appid] = games.get(appid, 0.0) + cut - start
            start = cut
    return out


def per_day(sessions, now: float) -> dict[date, float]:
    """Secondes jouées par jour local, tous jeux confondus."""
    return {d: sum(g.values()) for d, g in per_day_games(sessions, now).items()}


def daily_games(sessions, now: float, days: int = 7) -> list[tuple[date, dict[int, float]]]:
    """Les `days` derniers jours (aujourd'hui en dernier) : {appid: secondes}, vide sans jeu."""
    totals = per_day_games(sessions, now)
    today = datetime.fromtimestamp(now).date()
    return [(d, dict(totals.get(d, {}))) for d in (today - timedelta(days=i) for i in range(days - 1, -1, -1))]


def weekly_games(sessions, now: float, weeks: int = 8) -> list[tuple[date, dict[int, float]]]:
    """Les `weeks` dernières semaines (lundi de chaque semaine, la courante en dernier)."""
    monday = datetime.fromtimestamp(now).date()
    monday -= timedelta(days=monday.weekday())
    starts = [monday - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]
    out: dict[date, dict[int, float]] = {m: {} for m in starts}
    for day, games in per_day_games(sessions, now).items():
        week = out.get(day - timedelta(days=day.weekday()))
        if week is not None:
            for appid, secs in games.items():
                week[appid] = week.get(appid, 0.0) + secs
    return [(m, out[m]) for m in starts]


def month_starts(now: float, months: int) -> list[date]:
    """1ers des `months` derniers mois (le courant en dernier)."""
    d = datetime.fromtimestamp(now).date()
    index = d.year * 12 + d.month - 1
    return [date(i // 12, i % 12 + 1, 1) for i in range(index - months + 1, index + 1)]


def monthly_games(sessions, now: float, months: int = 6) -> list[tuple[date, dict[int, float]]]:
    """Les `months` derniers mois calendaires (1er de chaque mois, le courant en dernier)."""
    starts = month_starts(now, months)
    out: dict[date, dict[int, float]] = {m: {} for m in starts}
    for day, games in per_day_games(sessions, now).items():
        month = out.get(day.replace(day=1))
        if month is not None:
            for appid, secs in games.items():
                month[appid] = month.get(appid, 0.0) + secs
    return [(m, out[m]) for m in starts]


def daily(sessions, now: float, days: int = 7) -> list[tuple[date, float]]:
    """Les `days` derniers jours (aujourd'hui en dernier), jours sans jeu à 0."""
    return [(d, sum(g.values())) for d, g in daily_games(sessions, now, days)]


def weekly(sessions, now: float, weeks: int = 8) -> list[tuple[date, float]]:
    """Les `weeks` dernières semaines (lundi de chaque semaine, la courante en dernier)."""
    return [(d, sum(g.values())) for d, g in weekly_games(sessions, now, weeks)]


def monthly(sessions, now: float, months: int = 6) -> list[tuple[date, float]]:
    """Les `months` derniers mois (1er de chaque mois, le courant en dernier)."""
    return [(d, sum(g.values())) for d, g in monthly_games(sessions, now, months)]


def group_games(series, max_games: int = MAX_GAMES):
    """Répartition par jeu d'un histogramme : les jeux de la période, du plus joué au moins
    joué ; au-delà de `max_games` jeux, les plus petits sont regroupés sous `OTHERS`.
    Renvoie (légende [(appid, secondes sur la période)], barres [(date, [(appid, secondes)])]),
    les morceaux de chaque barre dans l'ordre de la légende (le 1er en bas)."""
    totals: dict[int, float] = {}
    for _, games in series:
        for appid, secs in games.items():
            if secs > 0:
                totals[appid] = totals.get(appid, 0.0) + secs
    order = sorted(totals, key=lambda a: (-totals[a], a))
    keep = order if len(order) <= max_games else order[:max_games - 1]
    rank = {a: i for i, a in enumerate(keep)}
    legend = [(a, totals[a]) for a in keep]
    if len(keep) < len(order):
        legend.append((OTHERS, sum(totals[a] for a in order[len(keep):])))
        rank[OTHERS] = len(keep)
    bars = []
    for d, games in series:
        parts: dict[int, float] = {}
        for appid, secs in games.items():
            if secs > 0:
                key = appid if appid in keep else OTHERS
                parts[key] = parts.get(key, 0.0) + secs
        bars.append((d, sorted(parts.items(), key=lambda p: rank[p[0]])))
    return legend, bars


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
