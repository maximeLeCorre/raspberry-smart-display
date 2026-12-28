"""Écrans du module Steam (code-drawn) : écran du jeu à onglets + bilan de session.

`steam` : en-tête (logo du jeu, durée de la session) + onglets Vue, Perf, Succès,
Guides, Amis, Captures, Stats, sur le fond de la page magasin flouté et voilé. Les
cartes de la Vue mènent à leur onglet. Ouvert depuis la tuile du jeu de l'accueil.
Stats = temps de jeu sur 7 jours glissants / par semaine / par mois (histogramme empilé par jeu), top du mois,
succès les plus proches. Aperçu « Jeux » (tuile hors jeu, `preview`) ou aucune session
connue : stats seules, tous jeux (Steam + League…), sur fond neutre (ni fond du jeu ni succès proches).
`steam_recap` : bilan à la fermeture du jeu (durée, succès, captures, GPU max).

Redessin complet quand la signature change (données du module, onglet, minute).
Tout état est **écrit** (« Tout va bien », « GPU chaud », « en ligne »…), la
couleur d'accent du jeu n'est que décorative.
"""

from __future__ import annotations

import time

import pygame

from inputs import ACTION_BACK
from modules.steam import stats
from modules.steam.art import DEFAULT_ACCENT
from modules.steam.session import ACH_FILTERS, ACH_SORTS, filter_sort, fmt_duration
from modules.steam.steam_web import FRIEND_SECTIONS
from modules.system.news_screen import wrap_text
from screen import Screen

try:
    import qrcode
except ImportError:          # QR code facultatif (guides : bouton « Ouvrir sur le PC » seul)
    qrcode = None

WHITE = (235, 235, 240)
DIM = (160, 180, 210)
FAINT = (120, 140, 170)
GREEN = (110, 210, 130)
ORANGE = (230, 170, 70)
RED = (235, 120, 120)
DARK = (10, 15, 24)
CARD = (14, 20, 32, 215)
CARD_BORDER = (38, 50, 78)
TRACK = (34, 44, 66)
# Morceaux des histogrammes par jeu (palette Okabe-Ito, lisible par les daltoniens) ; un
# morceau sur deux hachuré, et la légende écrit chaque jeu dans l'ordre de l'empilement.
GAME_COLORS = ((230, 159, 0), (86, 180, 233), (240, 228, 66), (0, 158, 115), (204, 121, 167))
OTHERS_COLOR = (130, 140, 160)

RETOUR_RECT = pygame.Rect(690, 0, 110, 58)
LANG_LABELS = {"fr": "FR", "en": "EN"}
GUIDE_ROWS = 4                  # guides visibles à la fois (▲/▼ pour les autres)
TABS = [("vue", "Vue"), ("actus", "Actus"), ("perf", "Perf"), ("succes", "Succès"), ("guides", "Guides"),
        ("amis", "Amis"), ("captures", "Captures"), ("stats", "Stats")]
STATS_VIEWS = (("jours", "7 jours"), ("semaines", "Semaines"), ("mois", "Mois"), ("top", "Top du mois"),
               ("proches", "Succès proches"))
TAB_Y, TAB_H = 116, 46
CONTENT = pygame.Rect(12, 174, 776, 294)


def fit(text: str, font: pygame.font.Font, max_w: int) -> str:
    if font.size(text)[0] <= max_w:
        return text
    while text and font.size(text + "…")[0] > max_w:
        text = text[:-1]
    return text.rstrip() + "…"


def gb(v: float) -> str:
    """9.8 -> « 9,8 Go »."""
    return f"{v:.1f} Go".replace(".", ",")


def ago(epoch: float, now: float | None = None) -> str:
    """« aujourd'hui », « hier », « il y a 3 j », sinon la date."""
    now = now or time.time()
    days = int((now - epoch) // 86400)
    if days <= 0:
        return "aujourd'hui"
    if days == 1:
        return "hier"
    return f"il y a {days} j" if days < 30 else time.strftime("le %d/%m/%y", time.localtime(epoch))


def number(n: float | int) -> str:
    """12345 -> « 12 345 »."""
    return f"{n:,.0f}".replace(",", " ")


def card(surface, rect, border=CARD_BORDER, width=2) -> None:
    """Carte semi-transparente (le fond du jeu reste visible derrière)."""
    box = pygame.Surface(rect.size, pygame.SRCALPHA)
    pygame.draw.rect(box, CARD, box.get_rect(), border_radius=10)
    surface.blit(box, rect)
    pygame.draw.rect(surface, border, rect, width=width, border_radius=10)


def bar(surface, rect, ratio: float, color) -> None:
    pygame.draw.rect(surface, TRACK, rect, border_radius=rect.h // 2)
    if ratio > 0:
        fill = rect.copy()
        fill.w = max(rect.h, round(rect.w * min(ratio, 1)))
        pygame.draw.rect(surface, color, fill, border_radius=rect.h // 2)


def curve(surface, rect, points, lo, hi, color) -> None:
    """Courbe (t, v) mise à l'échelle dans `rect` (axe horizontal = temps)."""
    pts = [(t, v) for t, v in points if v is not None]
    if len(pts) < 2:
        return
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(t1 - t0, 1)
    xy = [(rect.x + (t - t0) / span * rect.w,
           rect.bottom - (min(max(v, lo), hi) - lo) / (hi - lo) * rect.h) for t, v in pts]
    pygame.draw.lines(surface, color, False, xy, 3)


class _SteamBase(Screen):
    bg_color = DARK

    def __init__(self, app):
        super().__init__(app)
        self.steam = app.modules["steam"]
        self.f_logo = pygame.font.Font(None, 50)
        self.f_big = pygame.font.Font(None, 52)
        self.f_mid = pygame.font.Font(None, 36)
        self.f_text = pygame.font.Font(None, 26)
        self.f_small = pygame.font.Font(None, 22)
        self.f_tiny = pygame.font.Font(None, 19)
        self._last = None

    def enter(self) -> None:
        self._last = None

    def _signature(self):
        return (self.steam.version, int(time.time() // 20), self.app.agent_connected)

    @property
    def accent(self):
        return self.steam.accent

    def _art(self) -> pygame.Surface | None:
        return self.steam.screen_art

    def draw(self, surface: pygame.Surface) -> list[pygame.Rect]:
        sig = self._signature()
        if sig == self._last:
            return []
        self._last = sig
        art = self._art()
        if art is not None:
            surface.blit(art, (0, 0))
        else:
            surface.fill(DARK)
        self._draw(surface)
        return [pygame.Rect(0, 0, self.width, self.height)]

    def _draw(self, surface) -> None:
        raise NotImplementedError

    def _header(self, surface, s, subtitle: str) -> None:
        logo = self.steam.logo_fit(360, 66)
        if logo is not None:
            surface.blit(logo, (18, 12 + (66 - logo.get_height()) // 2))
        else:
            surface.blit(self.f_logo.render(fit(s.name or "Jeu Steam", self.f_logo, 640), True, WHITE),
                         (18, 22))
        surface.blit(self.f_text.render(subtitle, True, self.accent), (18, 84))

    def _label(self, surface, text, pos, color=None) -> None:
        surface.blit(self.f_small.render(text.upper(), True, color or self.accent), pos)

    def _message(self, surface, rect, lines) -> None:
        y = rect.y + 16
        for line in lines:
            for part in wrap_text(line, self.f_text, rect.w - 32, 3):
                surface.blit(self.f_text.render(part, True, DIM), (rect.x + 16, y))
                y += 26
            y += 6

    @staticmethod
    def _ach_missing_text(s) -> str:
        if s.ach is not None:
            return "Ce jeu n'a pas de succès Steam."
        return "Succès indisponibles pour l'instant" if "ach" in s.tried else "Chargement des succès…"

    def _achievement_row(self, surface, item, x, y, w, right: str, unlocked: bool) -> None:
        """Icône + nom + description (succès caché : pas de description) + valeur à droite."""
        icon_rect = pygame.Rect(x, y, 40, 40)
        icon = self.steam.icon(item.get("icon", ""))
        if icon is not None:
            surface.blit(pygame.transform.smoothscale(icon, (40, 40)), icon_rect)
        else:
            pygame.draw.rect(surface, TRACK, icon_rect, border_radius=6)
        if not unlocked:          # pas encore débloqué : cadre en pointillés (écrit dans la légende)
            for i in range(0, 40, 8):
                for a, b in (((x + i, y), (x + i + 4, y)), ((x + i, y + 39), (x + i + 4, y + 39)),
                             ((x, y + i), (x, y + i + 4)), ((x + 39, y + i), (x + 39, y + i + 4))):
                    pygame.draw.line(surface, FAINT, a, b, 2)
        r = self.f_text.render(right, True, WHITE)
        surface.blit(r, r.get_rect(midright=(x + w, y + 20)))
        text_w = w - 52 - r.get_width() - 8
        surface.blit(self.f_text.render(fit(item["name"], self.f_text, text_w), True, WHITE), (x + 52, y + 2))
        desc = "succès caché" if item.get("hidden") and not unlocked else item.get("desc", "")
        surface.blit(self.f_tiny.render(fit(desc, self.f_tiny, text_w), True, DIM), (x + 52, y + 24))


class SteamScreen(_SteamBase):
    name = "steam"

    def __init__(self, app):
        super().__init__(app)
        self.tab = "vue"
        self.guide = 0
        self.guide_top = 0          # 1er guide visible (liste déroulante)
        self.friend_top = 0         # 1re ligne visible de la liste d'amis
        self.friend = ""            # SteamID de l'ami ouvert (fiche), "" = liste
        self.ach_filter = "all"     # onglet Succès : tous / obtenus / à obtenir
        self.ach_sort = "recent"
        self.ach_top = 0
        self.news_sel = 0           # onglet Actus : annonce ouverte, 1re visible, 1re ligne lue
        self.news_top = 0
        self.news_line = 0
        self.shot = 0
        self.stats_view = "jours"   # onglet Stats : jours (7 glissants) / semaines / mois / top / proches
        self.preview = False        # aperçu des stats seules (tuile « Jeux » hors jeu)
        self.notice = ("", 0.0)
        self._zones: list[tuple[pygame.Rect, str, object]] = []
        self._qr: dict[str, pygame.Surface] = {}

    def enter(self) -> None:
        super().enter()
        self.shot = 0

    @property
    def stats_only(self) -> bool:
        """Stats seules, tous jeux, fond neutre : aperçu demandé ou aucune session connue."""
        return self.preview or self.steam.shown is None

    @property
    def accent(self):
        return DEFAULT_ACCENT if self.stats_only else self.steam.accent

    def _art(self) -> pygame.Surface | None:
        return None if self.stats_only else self.steam.screen_art

    def show_tab(self, tab: str) -> None:
        self.tab = tab
        self._last = None

    def _signature(self):
        notice = self.notice[0] if time.monotonic() - self.notice[1] < 4 else ""
        return super()._signature() + (self.tab, self.guide, self.guide_top, self.friend_top,
                                       self.friend, self.ach_filter, self.ach_sort, self.ach_top,
                                       self.news_sel, self.news_top, self.news_line, self.shot,
                                       self.stats_view, self.stats_only, notice)

    # ---------------------------------------------------------------- entrées
    def handle_touch(self, pos):
        if RETOUR_RECT.collidepoint(pos):
            return ACTION_BACK
        for rect, kind, value in self._zones:
            if rect.collidepoint(pos):
                if kind == "tab":
                    self.show_tab(value)
                elif kind == "guide":
                    self.guide = value
                elif kind == "open":
                    ok = self.steam.open_guide(value)
                    self.notice = ("Ouvert sur le PC" if ok else "PC hors ligne", time.monotonic())
                elif kind == "scroll":
                    setattr(self, value[0], value[1])
                elif kind == "news":
                    self.news_sel, self.news_line = value, 0
                elif kind == "ach_option":
                    setattr(self, value[0], value[1])
                    self.ach_top = 0
                elif kind == "friend":
                    self.friend = value
                elif kind == "friend_action":
                    action, sid = value
                    ok = self.steam.friend_action(action, sid)
                    done = "Discussion ouverte sur le PC" if action == "chat" else "Connexion à sa partie…"
                    self.notice = (done if ok else "PC hors ligne", time.monotonic())
                elif kind == "shot":
                    self.shot = value
                elif kind == "stats_view":
                    self.stats_view = value
                self._last = None
                return None
        return None

    # ---------------------------------------------------------------- rendu
    def _draw(self, surface) -> None:
        self._zones = []
        s = self.steam.shown
        if self.stats_only:        # aperçu, ou pas de jeu connu : les stats seules, tous jeux
            self._header_plain(surface)
            sources = self.steam.play_stats()["sources"]
            what = "tous les jeux Steam" if len(sources) == 1 else " + ".join(sources)
            surface.blit(self.f_text.render(f"TEMPS DE JEU · {what}", True, self.accent), (18, 84))
            self._tab_stats(surface, None, False, pygame.Rect(CONTENT.x, TAB_Y, CONTENT.w,
                                                              CONTENT.bottom - TAB_Y))
            return
        live = self.steam.session is s
        sub = (f"EN JEU · {fmt_duration(s.duration())} de session" if live
               else f"SESSION TERMINÉE · {fmt_duration(s.duration())}")
        self._header(surface, s, sub)
        self._retour(surface)
        self._tabs(surface)
        getattr(self, f"_tab_{self.tab}")(surface, s, live)

    def _header_plain(self, surface) -> None:
        surface.blit(self.f_logo.render("Jeux", True, WHITE), (18, 22))     # aperçu : Steam + hors Steam
        self._retour(surface)

    def _retour(self, surface) -> None:
        t = self.f_text.render("RETOUR", True, (200, 200, 210))
        surface.blit(t, t.get_rect(center=RETOUR_RECT.center))

    def _tabs(self, surface) -> None:
        gap = 6
        w = (CONTENT.w - gap * (len(TABS) - 1)) / len(TABS)
        for i, (key, label) in enumerate(TABS):
            rect = pygame.Rect(round(CONTENT.x + i * (w + gap)), TAB_Y, round(w), TAB_H)
            on = key == self.tab
            if on:
                pygame.draw.rect(surface, self.accent, rect, border_radius=8)
            else:
                card(surface, rect)
            t = self.f_text.render(label, True, DARK if on else WHITE)
            surface.blit(t, t.get_rect(center=rect.center))
            self._zones.append((rect, "tab", key))

    # ---------------------------------------------------------------- Vue
    def _tab_vue(self, surface, s, live) -> None:
        w, h = (CONTENT.w - 10) // 2, (CONTENT.h - 10) // 2
        cells = [pygame.Rect(CONTENT.x + c * (w + 10), CONTENT.y + r * (h + 10), w, h)
                 for r in range(2) for c in range(2)]
        for rect, fn, tab in zip(cells, (self._card_session, self._card_pc, self._card_online,
                                         self._card_ach), ("actus", "perf", "amis", "succes")):
            card(surface, rect)
            fn(surface, rect.inflate(-28, -20), s, live)
            if tab:
                self._zones.append((rect, "tab", tab))

    def _card_session(self, surface, r, s, live) -> None:
        self._label(surface, "Session", r.topleft)
        big = self.f_big.render(fmt_duration(s.duration()), True, WHITE)
        surface.blit(big, (r.x, r.y + 24))
        since = time.strftime("%H:%M", time.localtime(s.started))
        surface.blit(self.f_small.render(f"depuis {since}", True, DIM), (r.x + big.get_width() + 12, r.y + 44))
        if s.playtime is not None:
            total = s.playtime * 60 + (s.duration() if live else 0)
            line = f"Total sur le jeu : {fmt_duration(total)}"
        else:
            line = "Total sur le jeu : clé Steam ou profil public requis"
        surface.blit(self.f_small.render(fit(line, self.f_small, r.w), True, DIM), (r.x, r.y + 76))
        new = s.new_news()
        if new:
            text = f"Nouveau : {new[0]['title']}"
            surface.blit(self.f_small.render(fit(text, self.f_small, r.w), True, self.accent), (r.x, r.y + 100))

    def _card_pc(self, surface, r, s, live) -> None:
        self._label(surface, "PC", r.topleft)
        perf = self.steam.perf if live else None
        if not perf:
            surface.blit(self.f_text.render("Perfs indisponibles", True, FAINT), (r.x, r.y + 30))
            return
        hot = self.steam.gpu_hot()
        state = self.f_small.render("GPU chaud" if hot else "Tout va bien", True, ORANGE if hot else GREEN)
        surface.blit(state, state.get_rect(topright=(r.right, r.y)))
        gpu = perf.get("gpu") or {}
        ram = perf.get("ram") or [0, 1]
        rows = [("CPU", (perf.get("cpu") or 0) / 100, f"{perf.get('cpu', 0):.0f} %")]
        if gpu:
            rows.append(("GPU", (gpu.get("util") or 0) / 100, f"{gpu.get('util', 0):.0f} %"))
        rows.append(("RAM", ram[0] / max(ram[1], 1), gb(ram[0])))
        for i, (name, ratio, val) in enumerate(rows):
            y = r.y + 26 + i * 24
            surface.blit(self.f_small.render(name, True, WHITE), (r.x, y))
            bar(surface, pygame.Rect(r.x + 50, y + 4, r.w - 140, 10), ratio, DIM)
            v = self.f_small.render(val, True, WHITE)
            surface.blit(v, v.get_rect(topright=(r.right, y)))
        if gpu.get("temp") is not None:
            surface.blit(self.f_tiny.render(f"GPU {gpu['temp']:.0f} °C", True, DIM), (r.x, r.y + 26 + len(rows) * 24))

    def _card_online(self, surface, r, s, live) -> None:
        self._label(surface, "En ligne", r.topleft)
        n = s.players
        big = self.f_big.render(number(n) if n is not None else "—", True, WHITE)
        surface.blit(big, (r.x, r.y + 24))
        surface.blit(self.f_small.render("joueurs sur le jeu", True, DIM), (r.x + big.get_width() + 12, r.y + 44))
        friends = s.friends
        if friends is None:
            line, more = "Amis : clé Steam ou profil public requis", ""
        else:
            same = [f["name"] for f in friends if f["same"]]
            arrived = s.recent_arrival(time.time())
            line = (f"{arrived} vient de lancer le jeu" if arrived
                    else f"{', '.join(same[:2])} joue{'nt' if len(same) > 1 else ''} aussi" if same
                    else "Aucun ami sur ce jeu")
            others = sum(1 for f in friends if 0 < f["rank"] < 4)      # connectés, hors ce jeu
            more = f"+ {others} ami{'s' if others > 1 else ''} en ligne" if others else ""
        surface.blit(self.f_small.render(fit(line, self.f_small, r.w), True, WHITE), (r.x, r.y + 76))
        if more:
            surface.blit(self.f_small.render(more, True, DIM), (r.x, r.y + 98))

    def _card_ach(self, surface, r, s, live) -> None:
        self._label(surface, "Succès", r.topleft)
        a = s.achievements()
        if a is None or not a["total"]:
            surface.blit(self.f_text.render(self._ach_missing_text(s), True, FAINT), (r.x, r.y + 30))
            return
        if not a["mine"]:
            surface.blit(self.f_text.render(f"{a['total']} succès", True, WHITE), (r.x, r.y + 30))
            surface.blit(self.f_small.render("Les tiens : clé Steam ou profil public requis", True, DIM),
                         (r.x, r.y + 62))
            return
        if a["session"]:
            t = self.f_small.render(f"+{len(a['session'])} cette session", True, self.accent)
            surface.blit(t, t.get_rect(topright=(r.right, r.y)))
        big = self.f_big.render(f"{a['unlocked']} / {a['total']}", True, WHITE)
        surface.blit(big, (r.x, r.y + 24))
        pct = round(100 * a["unlocked"] / a["total"])
        surface.blit(self.f_small.render(f"{pct} %", True, DIM), (r.x + big.get_width() + 12, r.y + 44))
        bar(surface, pygame.Rect(r.x, r.y + 72, r.w, 10), pct / 100, self.accent)
        if a["session"]:
            last = a["session"][0]
            ago = fmt_duration(time.time() - last["when"])
            surface.blit(self.f_small.render(fit(f"Dernier : {last['name']} (il y a {ago})", self.f_small, r.w),
                                             True, DIM), (r.x, r.y + 92))

    # ---------------------------------------------------------------- Actus
    def _tab_actus(self, surface, s, live) -> None:
        """Annonces officielles du jeu ; « NOUVEAU » = parue depuis ta dernière session."""
        news = s.news
        if not news:
            card(surface, CONTENT)
            self._message(surface, CONTENT, ["Chargement des actus du jeu…" if "news" not in s.tried
                                             else "Aucune annonce officielle récente pour ce jeu."])
            return
        self.news_sel = min(self.news_sel, len(news) - 1)
        self.news_top = min(self.news_top, max(0, len(news) - GUIDE_ROWS))
        n_new = len(s.new_news())
        head = (f"{n_new} nouvelle{'s' if n_new > 1 else ''} depuis ta dernière session" if s.since and n_new
                else f"{len(news)} annonces officielles")
        surface.blit(self.f_small.render(head, True, DIM), (CONTENT.x, CONTENT.y))
        for row, i in enumerate(range(self.news_top, min(self.news_top + GUIDE_ROWS, len(news)))):
            item = news[i]
            rect = pygame.Rect(CONTENT.x, CONTENT.y + 22 + row * 58, 300, 54)
            on = i == self.news_sel
            card(surface, rect, self.accent if on else CARD_BORDER)
            surface.blit(self.f_text.render(fit(item["title"], self.f_text, rect.w - 24), True, WHITE),
                         (rect.x + 12, rect.y + 8))
            meta = " · ".join(x for x in ("NOUVEAU" if s.is_new(item) else "", item["kind"], ago(item["date"])) if x)
            surface.blit(self.f_tiny.render(fit(meta, self.f_tiny, rect.w - 24), True,
                                            self.accent if s.is_new(item) else DIM), (rect.x + 12, rect.y + 32))
            self._zones.append((rect, "news", i))
        self._scroll(surface, pygame.Rect(CONTENT.x, CONTENT.bottom - 40, 300, 40), "news_top",
                     self.news_top, len(news), GUIDE_ROWS)

        item = news[self.news_sel]
        panel = pygame.Rect(CONTENT.x + 312, CONTENT.y, CONTENT.w - 312, CONTENT.h)
        card(surface, panel)
        x, w, y = panel.x + 14, panel.w - 28, panel.y + 10
        for line in wrap_text(item["title"], self.f_text, w, 2):
            surface.blit(self.f_text.render(line, True, WHITE), (x, y))
            y += 24
        date = time.strftime("%d/%m/%y", time.localtime(item["date"]))
        surface.blit(self.f_tiny.render(f"{item['kind']} · {date} ({ago(item['date'])})", True, DIM), (x, y + 2))
        y += 24
        lines: list[str] = []
        for para in (item["text"] or "Pas de texte.").split("\n"):
            lines += wrap_text(para, self.f_small, w, 60) if para.strip() else [""]
        per_page = max(1, (panel.bottom - 46 - y) // 21)
        self.news_line = min(self.news_line, max(0, len(lines) - 1))
        for line in lines[self.news_line:self.news_line + per_page]:
            surface.blit(self.f_small.render(line, True, (200, 210, 226)), (x, y))
            y += 21
        if len(lines) > per_page:
            self._scroll(surface, pygame.Rect(panel.x + 8, panel.bottom - 44, panel.w - 16, 38), "news_line",
                         self.news_line, len(lines), per_page)

    # ---------------------------------------------------------------- Perf
    def _tab_perf(self, surface, s, live) -> None:
        perf = self.steam.perf if live else None
        if not perf:
            card(surface, CONTENT)
            self._message(surface, CONTENT, ["Perfs du PC indisponibles (jeu fermé ou agent hors ligne)."])
            return
        gpu = perf.get("gpu") or {}
        ram = perf.get("ram") or [0, 1]
        rows = [("CPU", (perf.get("cpu") or 0) / 100, f"{perf.get('cpu', 0):.0f} %", "processeur")]
        if gpu:
            hot = self.steam.gpu_hot()
            detail = f"{gpu.get('temp', 0):.0f} °C · {'chaud' if hot else 'normal'}"
            if gpu.get("power") is not None:
                detail += f" · {gpu['power']:.0f} W"
            rows.append(("GPU", (gpu.get("util") or 0) / 100, f"{gpu.get('util', 0):.0f} %", detail))
        rows.append(("RAM", ram[0] / max(ram[1], 1), gb(ram[0]), f"sur {ram[1]:.0f} Go"))
        if gpu.get("vram"):
            u, t = gpu["vram"]
            rows.append(("VRAM", u / max(t, 1), gb(u), f"sur {t:.0f} Go"))
        left = pygame.Rect(CONTENT.x, CONTENT.y, 370, CONTENT.h)
        h = (left.h - 8 * (len(rows) - 1)) // len(rows)
        for i, (name, ratio, val, detail) in enumerate(rows):
            rect = pygame.Rect(left.x, left.y + i * (h + 8), left.w, h)
            card(surface, rect)
            cy = rect.centery
            surface.blit(self.f_text.render(name, True, WHITE), (rect.x + 14, cy - 10))
            bar(surface, pygame.Rect(rect.x + 80, cy - 10, 170, 10), ratio, DIM)
            surface.blit(self.f_tiny.render(detail, True, DIM), (rect.x + 80, cy + 4))
            v = self.f_mid.render(val, True, WHITE)
            surface.blit(v, v.get_rect(midright=(rect.right - 14, cy)))
        right = pygame.Rect(CONTENT.x + 382, CONTENT.y, CONTENT.w - 382, 200)
        card(surface, right)
        self._gpu_curve(surface, right.inflate(-28, -20))
        bottom = pygame.Rect(right.x, right.bottom + 8, right.w, CONTENT.bottom - right.bottom - 8)
        card(surface, bottom)
        self._label(surface, "Disque C:", (bottom.x + 14, bottom.y + 12))
        disk = perf.get("disk")
        surface.blit(self.f_mid.render(f"{disk:.0f} Go libres" if disk is not None else "—", True, WHITE),
                     (bottom.x + 14, bottom.y + 36))
        if gpu.get("name"):
            g = self.f_tiny.render(fit(gpu["name"], self.f_tiny, 170), True, DIM)
            surface.blit(g, g.get_rect(bottomright=(bottom.right - 14, bottom.bottom - 12)))

    def _gpu_curve(self, surface, r) -> None:
        hist = list(self.steam.perf_hist)
        temps = [(t, g) for t, _c, _u, g in hist if g is not None]
        self._label(surface, "Température GPU · 30 min", r.topleft)
        if temps:
            m = self.f_small.render(f"max {max(g for _t, g in temps):.0f} °C", True, DIM)
            surface.blit(m, m.get_rect(topright=(r.right, r.y)))
        plot = pygame.Rect(r.x + 34, r.y + 28, r.w - 34, r.h - 46)
        lo, hi = 30, 95
        alert_y = plot.bottom - (self.steam.gpu_alert - lo) / (hi - lo) * plot.h
        for x in range(plot.x, plot.right, 10):
            pygame.draw.line(surface, RED, (x, alert_y), (min(x + 5, plot.right), alert_y), 2)
        a = self.f_tiny.render(f"alerte {self.steam.gpu_alert:.0f} °C", True, RED)
        surface.blit(a, a.get_rect(bottomright=(plot.right, alert_y - 2)))
        for v in (30, 60, 90):
            y = plot.bottom - (v - lo) / (hi - lo) * plot.h
            surface.blit(self.f_tiny.render(f"{v}°", True, FAINT), (r.x, y - 7))
        pygame.draw.line(surface, TRACK, plot.bottomleft, plot.bottomright, 1)
        if len(temps) < 2:
            surface.blit(self.f_small.render("Relevés en cours…", True, FAINT), (plot.x + 8, plot.centery))
        curve(surface, plot, temps, lo, hi, self.accent)
        surface.blit(self.f_tiny.render("maintenant", True, FAINT),
                     self.f_tiny.render("maintenant", True, FAINT).get_rect(topright=(plot.right, plot.bottom + 3)))

    # ---------------------------------------------------------------- Succès
    def _tab_succes(self, surface, s, live) -> None:
        """Tous les succès : filtre (tous / obtenus / à obtenir), tri, 8 par page."""
        a = s.achievements()
        if a is None or not a["total"]:
            card(surface, CONTENT)
            self._message(surface, CONTENT, [self._ach_missing_text(s)])
            return
        # Barre de filtres puis de tris : le choix actif est plein (texte sombre).
        x, y = CONTENT.x, CONTENT.y
        chips = [("ach_filter", k, label) for k, label in ACH_FILTERS] if a["mine"] else []
        chips += [("ach_sort", k, label) for k, label in ACH_SORTS]
        for attr, key, label in chips:
            w = self.f_small.size(label)[0] + 26
            if attr == "ach_sort" and chips[0][0] == "ach_filter" and key == ACH_SORTS[0][0]:
                x += 14                                   # sépare les filtres des tris
            rect = pygame.Rect(x, y, w, 40)
            on = getattr(self, attr) == key
            if on:
                pygame.draw.rect(surface, self.accent, rect, border_radius=8)
            else:
                card(surface, rect)
            t = self.f_small.render(label, True, DARK if on else WHITE)
            surface.blit(t, t.get_rect(center=rect.center))
            self._zones.append((rect, "ach_option", (attr, key)))
            x += w + 6
        if a["mine"]:
            pct = round(100 * a["unlocked"] / a["total"])
            summary = self.f_small.render(f"{a['unlocked']} / {a['total']} · {pct} %", True, DIM)
            surface.blit(summary, summary.get_rect(midright=(CONTENT.right, y + 20)))

        filt = self.ach_filter if a["mine"] else "all"
        items = filter_sort(a["all"], filt, self.ach_sort)
        per_page = 8
        self.ach_top = min(self.ach_top, max(0, len(items) - 1))
        grid = pygame.Rect(CONTENT.x, y + 48, CONTENT.w, 4 * 50)
        col_w = (grid.w - 10) // 2
        for n, item in enumerate(items[self.ach_top:self.ach_top + per_page]):
            cell = pygame.Rect(grid.x + (n % 2) * (col_w + 10), grid.y + (n // 2) * 50, col_w, 46)
            card(surface, cell)
            self._ach_cell(surface, cell.inflate(-12, -6), item, s, a["mine"])
        if not items:
            card(surface, grid)
            empty = "Tous les succès sont obtenus !" if filt == "todo" else "Aucun succès obtenu pour l'instant."
            surface.blit(self.f_text.render(empty, True, FAINT), (grid.x + 16, grid.y + 16))
        bottom = pygame.Rect(CONTENT.x, CONTENT.bottom - 40, 420, 40)
        self._scroll(surface, bottom, "ach_top", self.ach_top, len(items), per_page)
        legend = ("Icône grise = pas encore obtenu." if a["mine"]
                  else "Tes succès : clé Steam + profil public requis.")
        surface.blit(self.f_tiny.render(legend, True, FAINT), (bottom.right + 14, bottom.y + 13))

    def _ach_cell(self, surface, r, item, s, mine: bool) -> None:
        """Icône + nom + description ; à droite le % des joueurs et le statut écrit."""
        hidden = item.get("hidden") and not item["when"] and mine     # pas de divulgâchage
        icon_rect = pygame.Rect(r.x, r.y, 36, 36)
        icon = None if hidden else self.steam.icon(item.get("icon", ""))
        if icon is not None:
            surface.blit(pygame.transform.smoothscale(icon, (36, 36)), icon_rect)
        else:
            pygame.draw.rect(surface, TRACK, icon_rect, border_radius=6)
        got = bool(item["when"])
        pct = f"{item['pct']:.1f} %".replace(".", ",") if item["pct"] is not None else ""
        if not mine:
            status = ""
        elif got:
            status = ("cette session" if item["when"] >= s.started
                      else "le " + time.strftime("%d/%m/%y", time.localtime(item["when"])))
        else:
            status = "à obtenir"
        p = self.f_small.render(pct, True, WHITE)
        st = self.f_tiny.render(status, True, self.accent if status == "cette session" else DIM)
        right_w = max(p.get_width(), st.get_width())
        surface.blit(p, p.get_rect(topright=(r.right, r.y)))
        surface.blit(st, st.get_rect(topright=(r.right, r.y + 20)))
        text_w = r.w - 46 - right_w - 8
        name = "Succès caché" if hidden else item["name"]
        desc = "nom et description révélés une fois obtenu" if hidden else item.get("desc", "")
        surface.blit(self.f_small.render(fit(name, self.f_small, text_w), True, WHITE if got or not mine else DIM),
                     (r.x + 46, r.y + 1))
        surface.blit(self.f_tiny.render(fit(desc, self.f_tiny, text_w), True, DIM), (r.x + 46, r.y + 21))

    # ---------------------------------------------------------------- listes
    def _scroll(self, surface, rect, attr, top, total, step) -> None:
        """Deux boutons (triangles dessinés : la police n'a pas ▲▼) + position écrite."""
        half = (rect.w - 90) // 2
        for i, (up, new) in enumerate(((True, max(0, top - step)),
                                       (False, min(max(0, total - 1), top + step)))):
            btn = pygame.Rect(rect.x + i * (half + 90), rect.y, half, rect.h)
            active = (top > 0) if up else (top + step < total)
            card(surface, btn)
            cx, cy = btn.centerx, btn.centery
            pts = ([(cx - 9, cy + 5), (cx + 9, cy + 5), (cx, cy - 6)] if up
                   else [(cx - 9, cy - 5), (cx + 9, cy - 5), (cx, cy + 6)])
            pygame.draw.polygon(surface, WHITE if active else TRACK, pts)
            if active:
                self._zones.append((btn, "scroll", (attr, new)))
        label = self.f_tiny.render(f"{min(top + 1, total)}-{min(top + step, total)} sur {total}", True, DIM)
        surface.blit(label, label.get_rect(center=rect.center))

    # ---------------------------------------------------------------- Guides
    def _tab_guides(self, surface, s, live) -> None:
        guides = s.guides
        if not guides:
            card(surface, CONTENT)
            langs = " et ".join({"fr": "français", "en": "anglais"}.get(x, x) for x in self.steam.web.guide_languages)
            self._message(surface, CONTENT, [
                "Guides : ajoute STEAM_API_KEY dans le .env du Pi." if not self.steam.web.has_key
                else "Chargement des guides…" if guides is None else f"Aucun guide en {langs} pour ce jeu."])
            return
        self.guide = min(self.guide, len(guides) - 1)
        self.guide_top = min(self.guide_top, max(0, len(guides) - GUIDE_ROWS))
        surface.blit(self.f_small.render(f"{len(guides)} guides · les mieux notés d'abord", True, DIM),
                     (CONTENT.x, CONTENT.y))
        for row, i in enumerate(range(self.guide_top, min(self.guide_top + GUIDE_ROWS, len(guides)))):
            g = guides[i]
            rect = pygame.Rect(CONTENT.x, CONTENT.y + 22 + row * 58, 360, 54)
            on = i == self.guide
            card(surface, rect, self.accent if on else CARD_BORDER)
            surface.blit(self.f_text.render(fit(g["title"], self.f_text, rect.w - 24), True, WHITE),
                         (rect.x + 12, rect.y + 8))
            votes = f"{g['positive']} % positifs" if g["positive"] is not None else "pas encore noté"
            lang = LANG_LABELS.get(g.get("lang"), "")
            surface.blit(self.f_tiny.render(" · ".join(x for x in (lang, votes, "sélectionné" if on else "") if x),
                                            True, DIM), (rect.x + 12, rect.y + 32))
            self._zones.append((rect, "guide", i))
        self._scroll(surface, pygame.Rect(CONTENT.x, CONTENT.bottom - 40, 360, 40), "guide_top",
                     self.guide_top, len(guides), GUIDE_ROWS)
        g = guides[self.guide]
        panel = pygame.Rect(CONTENT.x + 372, CONTENT.y, CONTENT.w - 372, CONTENT.h)
        card(surface, panel)
        x, w, y = panel.x + 14, panel.w - 28, panel.y + 12
        for line in wrap_text(g["title"], self.f_mid, w, 2):
            surface.blit(self.f_mid.render(line, True, WHITE), (x, y))
            y += 30
        meta = [{"fr": "en français", "en": "en anglais"}.get(g.get("lang"), ""),
                f"{g['positive']} % positifs" if g["positive"] is not None else "",
                f"{number(g['favorites'])} favoris" if g["favorites"] else ""]
        surface.blit(self.f_tiny.render(" · ".join(m for m in meta if m), True, DIM), (x, y + 2))
        y += 26
        for line in wrap_text(g["desc"] or "Pas de résumé.", self.f_small, w, 4):
            surface.blit(self.f_small.render(line, True, (200, 210, 226)), (x, y))
            y += 21
        qr = self._qr_for(g["id"])
        button = pygame.Rect(x, panel.bottom - 104, w - (104 if qr else 0), 92)
        pygame.draw.rect(surface, self.accent, button, border_radius=10)
        t = self.f_text.render("Ouvrir sur le PC", True, DARK)
        surface.blit(t, t.get_rect(center=(button.centerx, button.centery - 8)))
        notice = self.notice[0] if time.monotonic() - self.notice[1] < 4 else "dans le navigateur de Steam"
        n = self.f_tiny.render(notice, True, DARK)
        surface.blit(n, n.get_rect(center=(button.centerx, button.centery + 16)))
        self._zones.append((button, "open", g["id"]))
        if qr:
            surface.blit(qr, (panel.right - 14 - qr.get_width(), button.y))
            cap = self.f_tiny.render("téléphone", True, DIM)
            surface.blit(cap, cap.get_rect(midtop=(panel.right - 14 - qr.get_width() // 2, button.y + qr.get_height() + 2)))

    def _qr_for(self, guide_id: str) -> pygame.Surface | None:
        """QR code du guide (lien Steam) pour l'ouvrir sur le téléphone."""
        if qrcode is None:
            return None
        if guide_id not in self._qr:
            from modules.steam.steam_web import GUIDE_URL
            q = qrcode.QRCode(border=2, box_size=1)
            q.add_data(GUIDE_URL.format(id=guide_id))
            q.make(fit=True)
            matrix = q.get_matrix()
            side = len(matrix)
            img = pygame.Surface((side, side))
            img.fill((255, 255, 255))
            for yy, row in enumerate(matrix):
                for xx, on in enumerate(row):
                    if on:
                        img.set_at((xx, yy), (0, 0, 0))
            self._qr[guide_id] = pygame.transform.scale(img, (76, 76))
        return self._qr[guide_id]

    # ---------------------------------------------------------------- Amis
    def _tab_amis(self, surface, s, live) -> None:
        left = pygame.Rect(CONTENT.x, CONTENT.y, 290, CONTENT.h)
        card(surface, left)
        x = left.x + 14
        self._label(surface, "Joueurs sur le jeu", (x, left.y + 12))
        n = s.players
        surface.blit(self.f_big.render(number(n) if n is not None else "—", True, WHITE), (x, left.y + 36))
        surface.blit(self.f_small.render("en ligne maintenant" if live else "au dernier relevé", True, DIM),
                     (x, left.y + 76))
        plot = pygame.Rect(x, left.y + 110, left.w - 28, 120)
        pygame.draw.line(surface, TRACK, plot.bottomleft, plot.bottomright, 1)
        hist = s.players_hist
        if len(hist) >= 2:
            vals = [v for _t, v in hist]
            curve(surface, plot, hist, min(vals) * 0.95, max(vals) * 1.05 + 1, self.accent)
            surface.blit(self.f_tiny.render(f"Session : de {number(min(vals))} à {number(max(vals))}", True, DIM),
                         (x, plot.bottom + 10))
        else:
            surface.blit(self.f_small.render("Un relevé toutes les 2 min", True, FAINT), (x, plot.centery))

        right = pygame.Rect(CONTENT.x + 302, CONTENT.y, CONTENT.w - 302, CONTENT.h)
        friends = s.friends
        if friends is None:
            card(surface, right)
            self._message(surface, right, ["Amis : ajoute STEAM_API_KEY (.env du Pi) et rends ta liste d'amis "
                                           "publique dans Steam."])
            return
        chosen = next((f for f in friends if f["id"] and f["id"] == self.friend), None)
        if chosen is not None:
            self._friend_card(surface, right, chosen)
            return
        self.friend = ""
        online = sum(1 for f in friends if f["rank"] < 4)
        surface.blit(self.f_small.render(f"Amis Steam · {online} en ligne sur {len(friends)} · touche un ami",
                                         True, DIM), (right.x, right.y))
        # Lignes : titre de section puis ses amis (même jeu, en jeu, en ligne, absents, hors ligne).
        rows: list[tuple[str, object]] = []
        for rank, title in enumerate(FRIEND_SECTIONS):
            group = [f for f in friends if f["rank"] == rank]
            if group:
                rows.append(("section", f"{title} · {len(group)}"))
                rows += [("friend", f) for f in group]
        self.friend_top = min(self.friend_top, max(0, len(rows) - 1))
        list_rect = pygame.Rect(right.x, right.y + 22, right.w, right.h - 22 - 46)
        card(surface, list_rect)
        y, shown = list_rect.y + 6, 0
        for kind, item in rows[self.friend_top:]:
            h = 26 if kind == "section" else 44
            if y + h > list_rect.bottom - 4:
                break
            if kind == "section":
                self._label(surface, item, (list_rect.x + 12, y + 6))
            else:
                self._friend_row(surface, pygame.Rect(list_rect.x + 6, y, list_rect.w - 12, h - 2), item)
            y += h
            shown += 1
        if not rows:
            surface.blit(self.f_small.render("Aucun ami", True, FAINT), (list_rect.x + 12, list_rect.y + 12))
        self._scroll(surface, pygame.Rect(right.x, right.bottom - 40, right.w, 40), "friend_top",
                     self.friend_top, len(rows), max(shown, 1))

    def _friend_row(self, surface, rect, f) -> None:
        if f["same"]:
            pygame.draw.rect(surface, self.accent, rect, width=2, border_radius=8)
        tag = "MÊME JEU" if f["same"] else "EN JEU" if f["game"] else f["state"].upper()
        t = self.f_tiny.render(tag, True, DIM)
        surface.blit(t, t.get_rect(midright=(rect.right - 10, rect.centery)))
        w = rect.w - t.get_width() - 30
        surface.blit(self.f_text.render(fit(f["name"], self.f_text, w), True,
                                        WHITE if f["rank"] < 4 else FAINT), (rect.x + 8, rect.y + 3))
        detail = f"joue à {f['game']}" if f["game"] else f["state"]
        color = self.accent if f["same"] else GREEN if f["game"] else DIM
        surface.blit(self.f_tiny.render(fit(detail, self.f_tiny, w), True, color), (rect.x + 8, rect.y + 24))
        if f["id"]:
            self._zones.append((rect, "friend", f["id"]))

    def _friend_card(self, surface, rect, f) -> None:
        """Fiche d'un ami : discussion ou rejoindre sa partie, sur le PC (client Steam)."""
        card(surface, rect, self.accent if f["same"] else CARD_BORDER)
        x, w = rect.x + 16, rect.w - 32
        surface.blit(self.f_mid.render(fit(f["name"], self.f_mid, w), True, WHITE), (x, rect.y + 14))
        detail = f"joue à {f['game']}" if f["game"] else f["state"]
        surface.blit(self.f_text.render(fit(detail, self.f_text, w), True,
                                        self.accent if f["same"] else DIM), (x, rect.y + 46))
        buttons = [("Ouvrir la discussion sur le PC", ("chat", f["id"]))]
        if f["game"]:
            buttons.append(("Rejoindre sa partie", ("join", f["id"])))
        y = rect.y + 80
        for label, value in buttons:
            btn = pygame.Rect(x, y, w, 52)
            pygame.draw.rect(surface, self.accent, btn, border_radius=10)
            t = self.f_text.render(label, True, DARK)
            surface.blit(t, t.get_rect(center=btn.center))
            self._zones.append((btn, "friend_action", value))
            y += 60
        notice = self.notice[0] if time.monotonic() - self.notice[1] < 4 else ""
        hint = notice or "Inviter dans ton jeu : depuis le jeu (overlay Steam, Maj+Tab)."
        for line in wrap_text(hint, self.f_small, w, 2):
            surface.blit(self.f_small.render(line, True, WHITE if notice else DIM), (x, y + 2))
            y += 20
        back = pygame.Rect(x, rect.bottom - 54, w, 44)
        card(surface, back)
        t = self.f_text.render("Retour à la liste", True, WHITE)
        surface.blit(t, t.get_rect(center=back.center))
        self._zones.append((back, "friend", ""))

    # ---------------------------------------------------------------- Captures
    def _tab_captures(self, surface, s, live) -> None:
        shots = s.shots
        big = pygame.Rect(CONTENT.x, CONTENT.y, 480, CONTENT.h)
        if not shots:
            card(surface, CONTENT)
            self._message(surface, CONTENT, ["Aucune capture pendant cette session.",
                                             "Appuie sur F12 dans le jeu : la capture s'affiche ici aussitôt."])
            return
        self.shot = min(self.shot, len(shots) - 1)
        current = shots[self.shot]
        card(surface, big, self.accent)
        img = self.steam.shot_images.get(current["name"])
        inner = big.inflate(-4, -4)
        if img is not None:
            iw, ih = img.get_size()
            k = min(inner.w / iw, inner.h / ih)
            scaled = pygame.transform.smoothscale(img, (round(iw * k), round(ih * k)))
            surface.blit(scaled, scaled.get_rect(center=inner.center))
        else:
            surface.blit(self.f_small.render("Chargement de la capture…", True, FAINT), (inner.x + 16, inner.centery))
        band = pygame.Rect(inner.x, inner.bottom - 34, inner.w, 34)
        shade = pygame.Surface(band.size, pygame.SRCALPHA)
        shade.fill((6, 9, 16, 210))
        surface.blit(shade, band)
        at = time.strftime("%H:%M", time.localtime(current.get("at") or 0))
        ago = fmt_duration(time.time() - (current.get("at") or time.time()))
        surface.blit(self.f_small.render(f"Capture de {at} · il y a {ago}", True, WHITE), (band.x + 12, band.y + 9))
        pos = self.f_small.render(f"{self.shot + 1} / {len(shots)}", True, DIM)
        surface.blit(pos, pos.get_rect(midright=(band.right - 12, band.centery)))

        x0 = CONTENT.x + 492
        surface.blit(self.f_small.render(f"Cette session · {len(shots)} capture{'s' if len(shots) > 1 else ''}",
                                         True, DIM), (x0, CONTENT.y))
        tw = (CONTENT.right - x0 - 8) // 2
        for i, shot in enumerate(shots[:4]):
            rect = pygame.Rect(x0 + (i % 2) * (tw + 8), CONTENT.y + 22 + (i // 2) * 84, tw, 76)
            thumb = self.steam.shot_images.get(shot["name"])
            if thumb is not None:
                surface.blit(pygame.transform.smoothscale(thumb, rect.size), rect)
            else:
                card(surface, rect)
            pygame.draw.rect(surface, self.accent if i == self.shot else CARD_BORDER, rect, width=2,
                             border_radius=6)
            label = time.strftime("%H:%M", time.localtime(shot.get("at") or 0))
            surface.blit(self.f_tiny.render(label + (" · affichée" if i == self.shot else ""), True, WHITE),
                         (rect.x + 6, rect.bottom - 18))
            self._zones.append((rect, "shot", i))
        nav_y = CONTENT.bottom - 54
        for j, (label, delta) in enumerate((("Précédente", 1), ("Suivante", -1))):
            rect = pygame.Rect(x0 + j * (tw + 8), nav_y, tw, 54)
            card(surface, rect)
            t = self.f_text.render(label, True, WHITE)
            surface.blit(t, t.get_rect(center=rect.center))
            self._zones.append((rect, "shot", max(0, min(len(shots) - 1, self.shot + delta))))


    # ---------------------------------------------------------------- Stats
    def _tab_stats(self, surface, s, live, area=CONTENT) -> None:
        """Choix de la vue (le choix actif est plein, texte sombre) + totaux écrits à droite."""
        st = self.steam.play_stats()
        views = [v for v in STATS_VIEWS if s is not None or v[0] != "proches"]
        if self.stats_view not in dict(views):
            self.stats_view = views[0][0]
        x = area.x
        for key, label in views:
            rect = pygame.Rect(x, area.y, self.f_small.size(label)[0] + 26, 40)
            on = key == self.stats_view
            if on:
                pygame.draw.rect(surface, self.accent, rect, border_radius=8)
            else:
                card(surface, rect)
            t = self.f_small.render(label, True, DARK if on else WHITE)
            surface.blit(t, t.get_rect(center=rect.center))
            self._zones.append((rect, "stats_view", key))
            x = rect.right + 6
        totals = f"Aujourd'hui {fmt_duration(st['today'])} · 7 jours {fmt_duration(st['last7'])}"
        t = self.f_small.render(fit(totals, self.f_small, area.right - x - 10), True, DIM)
        surface.blit(t, t.get_rect(midright=(area.right, area.y + 20)))
        body = pygame.Rect(area.x, area.y + 48, area.w, area.h - 48)
        if self.stats_view == "jours":
            bars = st["daily_games"]["bars"]
            labels = [(stats.WEEKDAYS[d.weekday()], "auj." if i == len(bars) - 1 else str(d.day))
                      for i, (d, _) in enumerate(bars)]
            self._histogram(surface, body, st["daily_games"], labels, "sur 7 jours")
        elif self.stats_view == "semaines":
            bars = st["weekly_games"]["bars"]
            labels = [(f"{d.day:02d}/{d.month:02d}", "en cours" if i == len(bars) - 1 else "")
                      for i, (d, _) in enumerate(bars)]
            self._histogram(surface, body, st["weekly_games"], labels, "par semaine (lundi)")
        elif self.stats_view == "mois":
            bars = st["monthly_games"]["bars"]
            labels = [(stats.MONTHS_SHORT[d.month - 1],
                       "en cours" if i == len(bars) - 1 else str(d.year) if i == 0 or d.month == 1 else "")
                      for i, (d, _) in enumerate(bars)]
            self._histogram(surface, body, st["monthly_games"], labels, "par mois")
        elif self.stats_view == "top":
            self._top_month(surface, body, st)
        else:
            self._closest(surface, body, s)

    def _histogram(self, surface, rect, by_game, labels, what: str) -> None:
        """Barres verticales empilées par jeu (légende en haut, dans l'ordre de l'empilement :
        le 1er jeu en bas), durée totale écrite au-dessus de chaque barre, date en dessous."""
        card(surface, rect)
        inner = rect.inflate(-24, -16)
        bars = by_game["bars"]
        values = [sum(secs for _, secs in parts) for _, parts in bars]
        if not any(v >= 60 for v in values):
            self._label(surface, f"Temps de jeu {what}", inner.topleft)
            surface.blit(self.f_text.render("Aucune session Steam sur cette période.", True, FAINT),
                         (inner.x, inner.y + 34))
            return
        styles = self._legend(surface, pygame.Rect(inner.x, inner.y, inner.w, 40), by_game["legend"])
        top = max(values)
        n = len(values)
        slot = inner.w / n
        bar_w = min(42, round(slot * 0.66))
        chart = pygame.Rect(inner.x, inner.y + 48 + 20, inner.w, inner.h - 48 - 20 - 40)
        pygame.draw.line(surface, CARD_BORDER, (chart.x, chart.bottom), (chart.right, chart.bottom), 2)
        for i, (v, (_, parts), (line1, line2)) in enumerate(zip(values, bars, labels)):
            cx = round(inner.x + slot * (i + 0.5))
            last = i == n - 1
            h = max(round(chart.h * v / top), 4) if v >= 60 else 0
            if h:
                b = pygame.Rect(cx - bar_w // 2, chart.bottom - h, bar_w, h)
                done = 0.0
                for appid, secs in parts:          # bornes cumulées : pas de trou d'arrondi
                    y0 = b.bottom - round(h * done / v)
                    done += secs
                    y1 = b.bottom - round(h * done / v)
                    if y0 > y1:
                        self._segment(surface, pygame.Rect(b.x, y1, b.w, y0 - y1), *styles[appid],
                                      top=y1 == b.y)
                val = self.f_tiny.render(stats.short_hours(v), True, WHITE)
                surface.blit(val, val.get_rect(midbottom=(cx, b.y - 3)))
            for k, text in enumerate((line1, line2)):
                if text:
                    lab = self.f_tiny.render(text, True, WHITE if last else DIM)
                    surface.blit(lab, lab.get_rect(midtop=(cx, chart.bottom + 5 + 17 * k)))

    def _legend(self, surface, rect, legend) -> dict:
        """Une case par jeu (pastille au motif de ses morceaux, nom, temps sur la période) ;
        renvoie {appid: (couleur, hachuré)}."""
        styles = {}
        w = rect.w / max(len(legend), 1)
        for i, (appid, secs, name) in enumerate(legend):
            style = ((OTHERS_COLOR, False) if appid == stats.OTHERS
                     else (GAME_COLORS[i % len(GAME_COLORS)], i % 2 == 1))
            styles[appid] = style
            x = round(rect.x + i * w)
            self._segment(surface, pygame.Rect(x, rect.y + 3, 16, 16), *style, top=True)
            text_w = round(w) - 22 - 6
            surface.blit(self.f_small.render(fit(name, self.f_small, text_w), True, WHITE), (x + 22, rect.y + 2))
            surface.blit(self.f_tiny.render(fit(fmt_duration(secs), self.f_tiny, text_w), True, DIM),
                         (x + 22, rect.y + 22))
        return styles

    @staticmethod
    def _segment(surface, rect, color, hatched: bool, top: bool = False) -> None:
        """Morceau de barre : plein, ou hachuré en diagonale (lisible sans les couleurs) ;
        fin trait sombre au-dessus pour séparer deux jeux."""
        radius = 5 if top else 0
        pygame.draw.rect(surface, color, rect, border_top_left_radius=radius, border_top_right_radius=radius)
        if hatched:
            clip = surface.get_clip()
            surface.set_clip(rect.clip(clip) if clip else rect)
            for k in range(-rect.h, rect.w, 8):
                pygame.draw.line(surface, DARK, (rect.x + k, rect.bottom), (rect.x + k + rect.h, rect.y), 2)
            surface.set_clip(clip)
        if not top and rect.h > 2:
            pygame.draw.line(surface, DARK, rect.topleft, (rect.right - 1, rect.y), 1)

    def _top_month(self, surface, rect, st) -> None:
        """Jeux les plus joués depuis le 1er du mois : rang, nom, barre, durée, sessions."""
        card(surface, rect)
        inner = rect.inflate(-28, -20)
        self._label(surface, f"Top de {st['month']}", inner.topleft)
        total = self.f_small.render(f"total {fmt_duration(st['month_total'])}", True, DIM)
        surface.blit(total, total.get_rect(topright=(inner.right, inner.y)))
        top = st["top"]
        if not top:
            surface.blit(self.f_text.render("Aucune session Steam ce mois-ci.", True, FAINT),
                         (inner.x, inner.y + 34))
            return
        row_h = min(48, (inner.h - 28) // len(top))
        best = top[0]["seconds"] or 1
        for i, g in enumerate(top):
            y = inner.y + 28 + i * row_h
            surface.blit(self.f_mid.render(str(i + 1), True, self.accent), (inner.x, y + 2))
            dur = self.f_text.render(fmt_duration(g["seconds"]), True, WHITE)
            surface.blit(dur, dur.get_rect(topright=(inner.right, y)))
            n = g["sessions"]
            sub = self.f_tiny.render(f"{n} session{'s' if n > 1 else ''}", True, DIM)
            surface.blit(sub, sub.get_rect(topright=(inner.right, y + 22)))
            name_w = inner.w - 36 - 110
            surface.blit(self.f_text.render(fit(g["name"], self.f_text, name_w), True, WHITE), (inner.x + 36, y))
            bar(surface, pygame.Rect(inner.x + 36, y + 26, name_w, 10), g["seconds"] / best, self.accent)

    def _closest(self, surface, rect, s) -> None:
        """Succès non obtenus rares mais atteignables du jeu affiché (2 colonnes × 4)."""
        items = self.steam.closest_achievements(s)
        if items is None:
            card(surface, rect)
            a = s.achievements()
            text = (self._ach_missing_text(s) if a is None or not a["total"]
                    else "Tes succès : clé Steam + profil public requis.")
            self._message(surface, rect, [text])
            return
        if not items:
            card(surface, rect)
            self._message(surface, rect, ["Tous les succès sont obtenus !"])
            return
        lo, hi = self.steam.near_pct
        col_w = (rect.w - 10) // 2
        for n, item in enumerate(items[:8]):
            cell = pygame.Rect(rect.x + (n % 2) * (col_w + 10), rect.y + (n // 2) * 50, col_w, 46)
            card(surface, cell)
            self._ach_cell(surface, cell.inflate(-12, -6), item, s, True)
        legend = (f"À obtenir, rares mais atteignables : obtenus par {lo:g} à {hi:g} % des joueurs, "
                  "les plus courants d'abord.")
        surface.blit(self.f_tiny.render(fit(legend, self.f_tiny, rect.w), True, FAINT),
                     (rect.x, rect.y + (len(items[:8]) + 1) // 2 * 50 + 6))


class SteamRecapScreen(_SteamBase):
    """Bilan affiché à la fermeture du jeu (retour à l'accueil : bouton ou délai d'inactivité)."""
    name = "steam_recap"

    def __init__(self, app):
        super().__init__(app)
        self._zones: list[tuple[pygame.Rect, str]] = []

    def handle_touch(self, pos):
        for rect, kind in self._zones:
            if rect.collidepoint(pos):
                if kind == "home":
                    return ACTION_BACK
                self.steam.open_screen("captures")      # captures de la dernière session
                return None
        return None

    def _draw(self, surface) -> None:
        self._zones = []
        s = self.steam.last
        if s is None:
            self._message(surface, CONTENT, ["Pas de session récente."])
            self._button(surface, pygame.Rect(406, 406, 382, 62), "Accueil", "home", True)
            return
        end = time.strftime("%H:%M", time.localtime(s.ended or time.time()))
        start = time.strftime("%H:%M", time.localtime(s.started))
        self._header(surface, s, f"SESSION TERMINÉE · DE {start} À {end}")
        a = s.achievements()
        tiles = [("Durée", fmt_duration(s.duration()),
                  f"total {fmt_duration(s.playtime * 60 + s.duration())}" if s.playtime is not None else ""),
                 ("Succès", f"+{len(a['session'])}" if a and a["mine"] else "—",
                  f"{a['unlocked']} / {a['total']}" if a and a["mine"] else "clé Steam requise"),
                 ("Captures", str(len(s.shots)), "voir la galerie" if s.shots else "aucune"),
                 ("PC", f"{s.gpu_max:.0f} °C" if s.gpu_max is not None else "—",
                  ("GPU max · alerte dépassée" if s.gpu_max >= self.steam.gpu_alert else "GPU max · aucune alerte")
                  if s.gpu_max is not None else "pas de relevé")]
        w = (CONTENT.w - 30) // 4
        for i, (label, value, sub) in enumerate(tiles):
            rect = pygame.Rect(CONTENT.x + i * (w + 10), 120, w, 112)
            card(surface, rect)
            l = self.f_small.render(label.upper(), True, self.accent)
            surface.blit(l, l.get_rect(midtop=(rect.centerx, rect.y + 14)))
            v = self.f_big.render(value, True, WHITE)
            surface.blit(v, v.get_rect(center=(rect.centerx, rect.centery + 2)))
            t = self.f_tiny.render(fit(sub, self.f_tiny, rect.w - 12), True, DIM)
            surface.blit(t, t.get_rect(midbottom=(rect.centerx, rect.bottom - 12)))
        box = pygame.Rect(CONTENT.x, 244, CONTENT.w, 150)
        card(surface, box)
        self._label(surface, "Débloqués pendant la session", (box.x + 16, box.y + 12))
        items = a["session"][:4] if a and a["mine"] else []
        for i, item in enumerate(items):
            x = box.x + 16 + (i % 2) * (box.w // 2)
            y = box.y + 38 + (i // 2) * 50
            pct = f"{item['pct']:.0f} %" if item["pct"] is not None else ""
            self._achievement_row(surface, item, x, y, box.w // 2 - 32, pct, True)
        if not items:
            surface.blit(self.f_small.render("Aucun succès débloqué cette fois." if a and a["mine"]
                                              else "Succès : clé Steam ou profil public requis.",
                                              True, FAINT), (box.x + 16, box.y + 44))
        self._button(surface, pygame.Rect(CONTENT.x, 406, 383, 62), "Voir les captures", "shots", False)
        self._button(surface, pygame.Rect(CONTENT.x + 393, 406, 383, 62), "Accueil", "home", True)

    def _button(self, surface, rect, label, kind, primary) -> None:
        if primary:
            pygame.draw.rect(surface, self.accent, rect, border_radius=10)
        else:
            card(surface, rect)
        t = self.f_text.render(label, True, DARK if primary else WHITE)
        surface.blit(t, t.get_rect(center=rect.center))
        self._zones.append((rect, kind))
