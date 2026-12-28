"""Images d'un jeu Steam : cache disque + fonds composés + couleur d'accent.

Cache SQLite `steam.db` (sauvegardée chaque jour, sauf la table `art` : les images
se retéléchargent) : une
ligne par (jeu, type) = octets bruts téléchargés ; + table `plays` = fin de ta
dernière session par jeu (actus « nouvelles depuis ta dernière session ») ; + table
`sessions` = historique de tes parties (stats : temps sur 7 jours / par semaine / par mois, top du mois). Fond = **fond de la page
magasin** (`background_raw`, souvent en WebP), à défaut la bannière
`library_hero`, puis l'en-tête `header`.

Composition (pygame seul, Pillow absent du Pi) : recadrage « cover » en 800×480,
flou par réduction/agrandissement, voile sombre. Fait une fois par jeu.
"""

from __future__ import annotations

import colorsys
import io
import sqlite3
import threading
from pathlib import Path

import pygame

from sqlite_db import open_db

DB_PATH = Path(__file__).resolve().parents[2] / "steam.db"
DEFAULT_ACCENT = (169, 198, 230)

SCHEMA = """
CREATE TABLE IF NOT EXISTS art (
    appid   INTEGER,
    kind    TEXT,
    image   BLOB,
    PRIMARY KEY (appid, kind)
);
CREATE TABLE IF NOT EXISTS plays (
    appid   INTEGER PRIMARY KEY,
    ended   REAL
);
CREATE TABLE IF NOT EXISTS sessions (
    appid   INTEGER,
    started REAL,
    ended   REAL,
    name    TEXT,
    PRIMARY KEY (appid, started)
);
"""


class ArtCache:
    """Octets bruts par (jeu, type) ; b'' = « n'existe pas » (ne pas redemander)."""

    def __init__(self, path: Path | None = None):
        self._lock = threading.Lock()
        self._conn = open_db(path or DB_PATH, check_same_thread=False)
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def get(self, appid: int, kind: str) -> bytes | None:
        with self._lock:
            row = self._conn.execute("SELECT image FROM art WHERE appid = ? AND kind = ?",
                                     (appid, kind)).fetchone()
        return bytes(row[0]) if row else None

    def put(self, appid: int, kind: str, image: bytes) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO art VALUES (?, ?, ?)",
                               (appid, kind, sqlite3.Binary(image)))
            self._conn.commit()

    def last_played(self, appid: int) -> float:
        """Fin de la dernière session de ce jeu (epoch), 0 = jamais vu par le Pi."""
        with self._lock:
            row = self._conn.execute("SELECT ended FROM plays WHERE appid = ?", (appid,)).fetchone()
        return float(row[0]) if row else 0.0

    def set_last_played(self, appid: int, ended: float) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO plays VALUES (?, ?)", (appid, ended))
            self._conn.commit()

    def save_session(self, appid: int, started: float, ended: float, name: str) -> None:
        """Crée ou prolonge une session (réécrite pendant le jeu : un arrêt du Pi en perd peu)."""
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?, ?, ?)",
                               (appid, started, ended, name))
            self._conn.commit()

    def has_sessions(self) -> bool:
        with self._lock:
            return self._conn.execute("SELECT 1 FROM sessions LIMIT 1").fetchone() is not None

    def sessions(self, since: float = 0.0) -> list[dict]:
        """Sessions terminant après `since` : [{appid, started, ended, name}]."""
        with self._lock:
            rows = self._conn.execute("SELECT appid, started, ended, name FROM sessions WHERE ended > ?"
                                      " ORDER BY started", (since,)).fetchall()
        return [{"appid": a, "started": s, "ended": e, "name": n or ""} for a, s, e, n in rows]


def load_image(raw: bytes | None) -> pygame.Surface | None:
    """Décodage (sans convert : appelable dans un worker)."""
    if not raw:
        return None
    try:
        return pygame.image.load(io.BytesIO(raw))
    except (pygame.error, ValueError):
        return None


def cover(image: pygame.Surface, size: tuple[int, int]) -> pygame.Surface:
    """Redimensionne pour couvrir `size` puis recadre au centre."""
    w, h = image.get_size()
    scale = max(size[0] / w, size[1] / h)
    scaled = pygame.transform.smoothscale(image.convert(), (max(1, round(w * scale)),
                                                            max(1, round(h * scale))))
    x, y = (scaled.get_width() - size[0]) // 2, (scaled.get_height() - size[1]) // 2
    return scaled.subsurface(pygame.Rect(x, y, *size)).copy()


def adaptive_veil(image: pygame.Surface, veil: float) -> float:
    """Voile réduit sur une image déjà sombre (certains fonds magasin sont délavés
    par Steam) : plein à partir d'une luminance moyenne de ~0.47, nul sous ~0.12."""
    r, g, b = pygame.transform.average_color(image)[:3]
    lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
    return veil * min(max((lum - 0.12) / 0.35, 0.0), 1.0)


def compose(image: pygame.Surface, size: tuple[int, int], veil: float, blur: int) -> pygame.Surface:
    """Fond prêt à l'emploi : recadré, flouté (`blur` px ~), assombri (`veil` 0-1,
    adapté à la luminosité de l'image)."""
    out = cover(image, size)
    if blur > 0:
        factor = max(2, blur * 2)
        small = pygame.transform.smoothscale(out, (max(1, size[0] // factor), max(1, size[1] // factor)))
        out = pygame.transform.smoothscale(small, size)
    veil = adaptive_veil(out, veil)
    if veil > 0:
        shade = pygame.Surface(size, pygame.SRCALPHA)
        shade.fill((6, 9, 16, round(255 * min(veil, 1))))
        out.blit(shade, (0, 0))
    return out


def accent_from(image: pygame.Surface | None) -> tuple[int, int, int]:
    """Couleur vive tirée de l'image, éclaircie pour rester lisible sur fond sombre.
    Purement décorative : aucun état n'est porté par elle seule."""
    if image is None:
        return DEFAULT_ACCENT
    small = pygame.transform.smoothscale(image, (24, 14))
    best, score = None, 0.0
    for x in range(24):
        for y in range(14):
            r, g, b = small.get_at((x, y))[:3]
            h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if v > 0.25 and s * v > score:
                best, score = (h, s), s * v
    if best is None or score < 0.12:      # image terne : accent par défaut
        return DEFAULT_ACCENT
    h, s = best
    r, g, b = colorsys.hsv_to_rgb(h, min(s, 0.45), 0.92)
    return round(r * 255), round(g * 255), round(b * 255)
