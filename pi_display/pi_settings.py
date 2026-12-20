"""Réglages faits sur l'écran du Pi, gardés dans `watch.db` (nom historique : ces
réglages venaient de la montre ; fichier gardé tel quel pour la sauvegarde et les
bases existantes). Aujourd'hui : période du winrate en sélection. Stockés en une
ligne JSON, réécrite à chaque changement ; les clés d'anciens réglages (amis suivis,
bouton Jouer réglé depuis la montre) sont ignorées.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlite_db import open_db

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "watch.db"


class PiSettings:
    def __init__(self, db_path: Path | None = None):
        self._db = open_db(db_path or DB_PATH, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT)")
        self._db.commit()
        self._saved: dict = {}
        self.winrate_days = 7                    # winrate en sélection (jours) ; 0 = depuis toujours
        row = self._db.execute("SELECT value FROM kv WHERE key = 'settings'").fetchone()
        if row:
            try:
                saved = json.loads(row[0])
            except ValueError:
                saved = {}
            self._saved = saved if isinstance(saved, dict) else {}
            if "winratePeriod" in self._saved:
                self.winrate_days = max(0, int(self._saved.get("winratePeriod") or 0))

    def set_winrate_days(self, days: int) -> None:
        self.winrate_days = max(0, int(days))
        self._saved["winratePeriod"] = self.winrate_days
        self._db.execute("INSERT OR REPLACE INTO kv VALUES ('settings', ?)", (json.dumps(self._saved),))
        self._db.commit()
