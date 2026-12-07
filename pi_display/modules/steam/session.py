"""Session de jeu Steam (lancement → fermeture) et mise en forme des durées."""

from __future__ import annotations

import time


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
        self.due: dict[str, float] = {}         # prochain rafraîchissement par donnée
        self.tried: set[str] = set()            # données déjà demandées au moins une fois

    def duration(self, now: float | None = None) -> float:
        return (self.ended or now or time.time()) - self.started

    def achievements(self) -> dict | None:
        """Résumé : total, débloqués, ceux de la session, plus courants manquants, plus rare."""
        if not self.ach:
            return None
        schema, mine, pct = self.ach["schema"], self.ach["mine"], self.ach["percents"]
        names = list(schema) or list(pct)
        total = len(names)
        out = {"total": total, "mine": mine is not None, "unlocked": 0, "session": [],
               "missing": [], "rarest": None}
        if mine is None:
            return out

        def item(api, when=0):
            meta = schema.get(api, {})
            return {"api": api, "name": meta.get("name", api), "desc": meta.get("desc", ""),
                    "hidden": meta.get("hidden", False), "pct": pct.get(api),
                    "icon": meta.get("icon" if when else "icongray", ""), "when": when}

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
