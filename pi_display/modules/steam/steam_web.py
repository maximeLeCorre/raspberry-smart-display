"""Steam côté Pi (internet) : magasin, API Web et CDN, stdlib urllib.

Sans clé : fiche magasin (`appdetails` : nom, **fond de la page magasin**
`background_raw`), images CDN (logo, bannière), joueurs en ligne, rareté
globale des succès. Avec `STEAM_API_KEY` (.env du Pi) + SteamID64 : tes succès,
ton temps de jeu, tes amis, les guides. ⚠️ Succès, temps de jeu et amis exigent un
profil Steam aux détails de jeu / liste d'amis **publics**.

Les fonctions `parse_*` sont pures (testées) ; les appels réseau renvoient None
en cas d'échec, jamais d'exception : toujours appelés hors boucle de rendu.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "pi-display/1.0 (raspberry-smart-display)"
STORE = "https://store.steampowered.com/api/appdetails"
API = "https://api.steampowered.com"
CDN = "https://cdn.cloudflare.steamstatic.com/steam/apps/{appid}/{name}"
GUIDE_URL = "https://steamcommunity.com/sharedfiles/filedetails/?id={id}"

# Statuts Steam (personastate) -> état écrit.
PERSONA = {0: "hors ligne", 1: "en ligne", 2: "occupé", 3: "absent", 4: "absent", 5: "en ligne",
           6: "en ligne"}
GUIDE_FILE_TYPES = (9, 10)       # EWorkshopFileType : guide web, guide intégré
ALL_GUIDES = 10                  # EPublishedFileInfoMatchingFileType « tous les guides »
GUIDES_FETCHED = 60              # guides lus (les mieux notés) avant le filtre de langue

# Langue d'un guide. ⚠️ Le champ `language` de Steam (ELanguage : 0 anglais, 2 français)
# est peu fiable (beaucoup de guides russes/espagnols restent à 0) : on écarte aussi
# les écritures non latines et les textes où dominent des mots d'une autre langue.
STEAM_LANGS = {0: "en", 2: "fr"}
STOPWORDS = {
    "fr": {"le", "la", "les", "des", "du", "et", "pour", "avec", "une", "un", "tous", "toutes",
           "comment", "obtenir", "succès", "carte", "où", "trouver", "est", "dans", "sur"},
    "en": {"the", "and", "guide", "how", "to", "all", "with", "for", "of", "your", "get", "map",
           "achievements", "achievement", "complete", "completion", "walkthrough", "in", "every"},
    "es": {"de", "del", "los", "las", "para", "cómo", "como", "guía", "logros", "todos", "si",
           "eres", "señor", "ubicaciones", "conseguir", "alma", "fácil", "y", "el", "en", "con"},
    "pt": {"conquistas", "guia", "todas", "os", "das", "dos", "com", "não", "você", "uma", "em"},
    "de": {"und", "der", "die", "das", "für", "mit", "alle", "erfolge", "anleitung", "ist"},
    "it": {"il", "gli", "della", "per", "tutti", "trofei", "obiettivi", "guida"},
}
NON_LATIN = re.compile(r"[\u0370-\u03ff\u0400-\u052f\u0590-\u06ff\u0e00-\u0e7f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
WORD = re.compile(r"[a-zà-öø-ÿ]+")


def guide_language(title: str, desc: str, steam_lang: int) -> str:
    """« fr », « en », ou autre (« es », « ru »…) d'après le texte et le champ Steam."""
    text = f"{title} {desc}"
    if NON_LATIN.search(text):
        return "autre"
    declared = STEAM_LANGS.get(steam_lang, "autre")
    if declared == "autre":
        return declared
    words = WORD.findall(text.lower())
    scores = {lang: sum(w in stop for w in words) for lang, stop in STOPWORDS.items()}
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        return declared                      # rien de parlant (« Hallownest Map ») : on croit Steam
    if best in ("fr", "en") and scores[best] >= scores.get(declared, 0):
        return best
    return declared if scores[declared] >= scores[best] else best


def http_get(url: str, timeout: float = 8.0) -> bytes | None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read() if resp.status == 200 else None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def get_json(url: str):
    raw = http_get(url)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


# ------------------------------------------------------------------ analyse
def parse_appdetails(appid: int, data) -> dict | None:
    """Nom + URL des images de la fiche magasin."""
    entry = (data or {}).get(str(appid)) or {}
    if not entry.get("success"):
        return None
    d = entry.get("data") or {}
    return {"name": d.get("name") or "", "background": d.get("background_raw") or d.get("background") or "",
            "header": d.get("header_image") or ""}


def parse_player_count(data) -> int | None:
    resp = (data or {}).get("response") or {}
    return int(resp["player_count"]) if resp.get("result") == 1 and "player_count" in resp else None


def parse_global_percents(data) -> dict[str, float]:
    rows = ((data or {}).get("achievementpercentages") or {}).get("achievements") or []
    out = {}
    for r in rows:
        try:
            out[r["name"]] = float(r["percent"])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def parse_schema(data) -> dict[str, dict]:
    """apiname -> {name, desc, hidden, icon, icongray}."""
    game = (data or {}).get("game") or {}
    rows = (game.get("availableGameStats") or {}).get("achievements") or []
    return {r["name"]: {"name": r.get("displayName") or r["name"], "desc": r.get("description") or "",
                        "hidden": bool(r.get("hidden")), "icon": r.get("icon") or "",
                        "icongray": r.get("icongray") or ""}
            for r in rows if r.get("name")}


def parse_player_achievements(data) -> dict[str, int] | None:
    """apiname -> date de déblocage (epoch, 0 = pas encore) ; None = profil privé."""
    stats = (data or {}).get("playerstats") or {}
    if not stats.get("success"):
        return None
    return {r["apiname"]: int(r.get("unlocktime") or 0) if r.get("achieved") else 0
            for r in stats.get("achievements") or [] if r.get("apiname")}


def parse_playtime(appid: int, data) -> int | None:
    """Minutes de jeu au total sur `appid`."""
    for g in ((data or {}).get("response") or {}).get("games") or []:
        if g.get("appid") == appid:
            return int(g.get("playtime_forever") or 0)
    return None


def parse_friend_ids(data) -> list[str]:
    return [f["steamid"] for f in ((data or {}).get("friendslist") or {}).get("friends") or []
            if f.get("steamid")]


OFFICIAL_FEED = "steam_community_announcements"
NEWS_TAGS = {"patchnotes": "Notes de mise à jour"}


def clean_bbcode(text: str) -> str:
    """Texte lisible depuis le BBCode/HTML des annonces Steam (images retirées, puces « • »)."""
    text = re.sub(r"\[img\].*?\[/img\]|\{STEAM_CLAN_IMAGE\}\S*|\[previewyoutube=[^\]]*\].*?\[/previewyoutube\]",
                  "", text, flags=re.S | re.I)
    text = re.sub(r"\[\*\]|<li>", "\n• ", text, flags=re.I)
    text = re.sub(r"\[/?h[1-6]\]|\[/?p\]|<br\s*/?>|</?p>|</?h[1-6]>", "\n", text, flags=re.I)
    text = re.sub(r"\[[^\]]{1,40}\]|<[^>]{1,200}>", "", text)
    text = html.unescape(text).replace("\r", "")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    out = "\n".join(lines)
    out = re.sub(r"•\s*\n+\s*", "• ", out)              # puce collée à son texte
    out = re.sub(r"\n{2,}(?=• )", "\n", out)              # liste sans ligne vide entre puces
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def parse_news(data) -> list[dict]:
    """Annonces **officielles** du jeu (pas les articles de presse relayés), récentes d'abord."""
    items = ((data or {}).get("appnews") or {}).get("newsitems") or []
    out = []
    for n in items:
        if n.get("feedname") != OFFICIAL_FEED or not n.get("title"):
            continue
        tags = [NEWS_TAGS[t] for t in n.get("tags") or [] if t in NEWS_TAGS]
        out.append({"id": str(n.get("gid") or ""), "title": n["title"].strip(), "date": int(n.get("date") or 0),
                    "kind": tags[0] if tags else "Annonce", "text": clean_bbcode(n.get("contents") or "")})
    out.sort(key=lambda n: -n["date"])
    return out


def clean_name(name: str) -> str:
    """Pseudo sans emojis ni symboles : la police de l'écran les dessine en carrés vides."""
    kept = "".join(c for c in name if not (unicodedata.category(c) in ("So", "Sk", "Cs", "Co", "Cn")
                                           or 0x2190 <= ord(c) <= 0x2BFF or ord(c) >= 0x1F000))
    return " ".join(kept.split()) or "?"


FRIEND_SECTIONS = ("Sur ce jeu", "En jeu", "En ligne", "Absents", "Hors ligne")


def parse_friends(data, appid: int) -> list[dict]:
    """Tous les amis : même jeu d'abord, puis en jeu, en ligne, absents, hors ligne
    (`rank` = index dans FRIEND_SECTIONS)."""
    out = []
    for p in ((data or {}).get("response") or {}).get("players") or []:
        state = int(p.get("personastate") or 0)
        game_id = int(p.get("gameid") or 0)
        rank = (0 if game_id == appid else 1 if game_id else 4 if not state
                else 2 if state in (1, 5, 6) else 3)
        out.append({"id": str(p.get("steamid") or ""), "name": clean_name(p.get("personaname") or "?"),
                    "state": PERSONA.get(state, "en ligne"), "game": p.get("gameextrainfo") or "",
                    "same": game_id == appid, "rank": rank})
    out.sort(key=lambda f: (f["rank"], f["name"].lower()))
    return out


def parse_guides(data, languages=("fr", "en")) -> list[dict]:
    """Guides dans `languages` (les mieux notés d'abord, comme Steam les renvoie)."""
    rows = ((data or {}).get("response") or {}).get("publishedfiledetails") or []
    out = []
    for r in rows:
        if r.get("file_type") not in GUIDE_FILE_TYPES or not r.get("title"):
            continue
        lang = guide_language(r["title"], r.get("short_description") or "", int(r.get("language") or 0))
        if languages and lang not in languages:
            continue
        votes = r.get("vote_data") or {}
        up, down = int(votes.get("votes_up") or 0), int(votes.get("votes_down") or 0)
        out.append({"id": str(r.get("publishedfileid")), "title": r["title"].strip(), "lang": lang,
                    "desc": (r.get("short_description") or "").strip(),
                    "positive": round(100 * up / (up + down)) if up + down else None,
                    "favorites": int(r.get("lifetime_favorited") or r.get("favorited") or 0)})
    return out


# ------------------------------------------------------------------ appels
class SteamWeb:
    def __init__(self, api_key: str = "", guide_languages=("fr", "en")):
        self.key = api_key
        self.guide_languages = tuple(guide_languages)

    @property
    def has_key(self) -> bool:
        return bool(self.key)

    def _api(self, path: str, **params) -> object:
        if self.key:
            params["key"] = self.key
        return get_json(f"{API}/{path}?{urllib.parse.urlencode(params)}")

    def news(self, appid: int) -> list[dict] | None:
        data = get_json(f"{API}/ISteamNews/GetNewsForApp/v2/?appid={appid}&count=40&maxlength=0&format=json")
        return None if data is None else parse_news(data)

    def appdetails(self, appid: int) -> dict | None:
        return parse_appdetails(appid, get_json(f"{STORE}?appids={appid}&l=french&cc=fr"))

    def player_count(self, appid: int) -> int | None:
        return parse_player_count(self._api("ISteamUserStats/GetNumberOfCurrentPlayers/v1/", appid=appid))

    def achievements(self, appid: int, steam_id: str) -> dict | None:
        """{schema, mine (None = profil privé / pas de clé), percents} ; None = aucun succès."""
        percents = parse_global_percents(self._api(
            "ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/", gameid=appid))
        schema, mine = {}, None
        if self.key:
            schema = parse_schema(self._api("ISteamUserStats/GetSchemaForGame/v2/", appid=appid, l="french"))
            if steam_id:
                mine = parse_player_achievements(self._api(
                    "ISteamUserStats/GetPlayerAchievements/v1/", appid=appid, steamid=steam_id))
        if not percents and not schema:
            return None
        return {"schema": schema, "mine": mine, "percents": percents}

    def playtime(self, appid: int, steam_id: str) -> int | None:
        if not (self.key and steam_id):
            return None
        return parse_playtime(appid, self._api("IPlayerService/GetOwnedGames/v1/", steamid=steam_id,
                                               include_played_free_games=1))

    def friends(self, appid: int, steam_id: str) -> list[dict] | None:
        if not (self.key and steam_id):
            return None
        ids = parse_friend_ids(self._api("ISteamUser/GetFriendList/v1/", steamid=steam_id,
                                         relationship="friend"))
        out = []
        for i in range(0, len(ids), 100):          # 100 profils max par appel
            out += parse_friends(self._api("ISteamUser/GetPlayerSummaries/v2/",
                                           steamids=",".join(ids[i:i + 100])), appid)
        out.sort(key=lambda f: (f["rank"], f["name"].lower()))
        return out

    def guides(self, appid: int) -> list[dict] | None:
        if not self.key:
            return None
        return parse_guides(self._api("IPublishedFileService/QueryFiles/v1/", query_type=0, appid=appid,
                                      filetype=ALL_GUIDES, numperpage=GUIDES_FETCHED, return_vote_data=1,
                                      return_short_description=1), self.guide_languages)

    @staticmethod
    def image(url: str) -> bytes | None:
        return http_get(url, timeout=15) if url else None

    @staticmethod
    def cdn(appid: int, name: str) -> str:
        return CDN.format(appid=appid, name=name)
