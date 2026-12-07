"""Session de jeu Steam (lancement → fermeture) et mise en forme des durées."""

from __future__ import annotations

import time


# Onglet Succès : filtres et tris (clé, libellé écrit sur le bouton).
ACH_FILTERS = (("all", "Tous"), ("got", "Obtenus"), ("todo", "À obtenir"))
ACH_SORTS = (("recent", "Récents"), ("rare", "Plus rares"), ("common", "Plus courants"), ("az", "A-Z"))


def filter_sort(items: list[dict], filt: str, sort: str) -> list[dict]:
    """Liste de l'onglet Succès. « Récents » : obtenus du plus récent au plus ancien,
    puis les autres du plus courant au plus rare (les plus faciles à aller chercher)."""
    if filt == "got":
        items = [i for i in items if i["when"]]
    elif filt == "todo":
        items = [i for i in items if not i["when"]]
    pct = {i["api"]: i["pct"] if i["pct"] is not None else -1 for i in items}
    if sort == "rare":
        return sorted(items, key=lambda i: (pct[i["api"]] < 0, pct[i["api"]]))
    if sort == "common":
        return sorted(items, key=lambda i: -pct[i["api"]])
    if sort == "az":
        return sorted(items, key=lambda i: i["name"].lower())
    return sorted(items, key=lambda i: (not i["when"], -i["when"], -pct[i["api"]]))


def fmt_duration(seconds: float) -> str:
    """« 1 h 05 », « 12 min »."""
    minutes = max(0, int(seconds // 60))
    return f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{minutes} min"


class Session:
    """Une partie d'un jeu : de son lancement à sa fermeture (gardée pour le bilan)."""

    def __init__(self, appid: int, name: str, started: float):
        self.appid, self.name, self.started = appid, name, started
        self.ended: float | None = None
        self.playtime: int | None = None        # minutes au total (Steam), relu au début
        self.players: int | None = None
        self.players_hist: list[tuple[float, int]] = []
        self.ach: dict | None = None            # {schema, mine, percents}
        self.friends: list[dict] | None = None
        self.guides: list[dict] | None = None
        self.gpu_max: float | None = None
        self.shots: list[dict] = []             # [{name, at}] du plus récent au plus ancien
        self.news: list[dict] | None = None     # annonces officielles du jeu
        self.since = 0.0                        # fin de la session précédente (0 = inconnue)
        self.arrivals: dict[str, tuple[str, float]] = {}   # ami arrivé sur le jeu : (nom, quand)
        self._same_seen: set[str] | None = None
        self.due: dict[str, float] = {}         # prochain rafraîchissement par donnée
        self.tried: set[str] = set()            # données déjà demandées au moins une fois

    RECENT_DAYS = 7          # sans session précédente connue : « récent » = 7 derniers jours

    def is_new(self, item: dict) -> bool:
        """Annonce parue depuis ta dernière session (ou ces 7 jours, faute de mieux)."""
        since = self.since or (self.started - self.RECENT_DAYS * 86400)
        return item["date"] > since

    def new_news(self) -> list[dict]:
        return [n for n in self.news or [] if self.is_new(n)]

    def friend_arrivals(self, friends: list[dict], now: float) -> list[dict]:
        """Amis passés sur ce jeu depuis le relevé précédent (le 1er relevé ne compte pas :
        ceux qui y jouaient déjà ne « viennent » pas de le lancer)."""
        same = {f["id"]: f for f in friends if f["same"] and f["id"]}
        before, self._same_seen = self._same_seen, set(same)
        if before is None:
            return []
        new = [same[i] for i in same if i not in before]
        for f in new:
            self.arrivals[f["id"]] = (f["name"], now)
        return new

    def recent_arrival(self, now: float, window: float = 600) -> str:
        """Nom du dernier ami arrivé sur le jeu il y a moins de `window` s, sinon ""."""
        recent = [(t, n) for n, t in self.arrivals.values() if now - t < window]
        return max(recent)[1] if recent else ""

    def duration(self, now: float | None = None) -> float:
        return (self.ended or now or time.time()) - self.started

    def achievements(self) -> dict | None:
        """Résumé : total, débloqués, ceux de la session, plus courants manquants, plus
        rare, et `all` = tous les succès (`when` = date d'obtention, 0 = pas obtenu)."""
        if not self.ach:
            return None
        schema, mine, pct = self.ach["schema"], self.ach["mine"], self.ach["percents"]
        names = list(schema) or list(pct)
        total = len(names)

        def item(api, when=0):
            meta = schema.get(api, {})
            colored = when or mine is None
            return {"api": api, "name": meta.get("name", api), "desc": meta.get("desc", ""),
                    "hidden": meta.get("hidden", False), "pct": pct.get(api),
                    "icon": meta.get("icon" if colored else "icongray", ""), "when": when}

        out = {"total": total, "mine": mine is not None, "unlocked": 0, "session": [],
               "missing": [], "rarest": None,
               "all": [item(a, (mine or {}).get(a, 0)) for a in names]}
        if mine is None:
            return out

        got = [item(a, mine[a]) for a in names if mine.get(a)]
        out["unlocked"] = len(got)
        out["session"] = sorted((g for g in got if g["when"] >= self.started),
                                key=lambda g: -g["when"])
        missing = [item(a) for a in names if not mine.get(a)]
        out["missing"] = sorted((m for m in missing if m["pct"] is not None),
                                key=lambda m: -m["pct"])
        rated = [g for g in got if g["pct"] is not None]
        out["rarest"] = min(rated, key=lambda g: g["pct"]) if rated else None
        return out
