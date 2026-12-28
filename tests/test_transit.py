"""Écran « Trains » : parse des réponses SIRI Lite de l'API PRIM (IDFM)."""

from __future__ import annotations

import time

from modules.transit.transit_feed import Departure, parse_departures, parse_messages
from modules.transit.transit_screen import minutes_label, status_text


def _visit(dest, aimed, expected=None, status="onTime", at_stop=False, mission="PEBU",
           platform="1"):
    """Un MonitoredStopVisit au format réel (cf. exemple de réponse PRIM)."""
    call = {"VehicleAtStop": at_stop, "DestinationDisplay": [{"value": dest}],
            "DepartureStatus": status, "DeparturePlatformName": {"value": platform}}
    if aimed:
        call["AimedDepartureTime"] = aimed
    if expected:
        call["ExpectedDepartureTime"] = expected
    return {"MonitoredVehicleJourney": {
        "LineRef": {"value": "STIF:Line::C01740:"},
        "DestinationName": [{"value": dest}], "DirectionName": [],
        "JourneyNote": [{"value": mission}], "MonitoredCall": call}}


def _stop_monitoring(visits):
    return {"Siri": {"ServiceDelivery": {"StopMonitoringDelivery": [
        {"MonitoredStopVisit": visits}]}}}


def test_parse_departures_trie_et_range_par_direction():
    deps = parse_departures(_stop_monitoring([
        _visit("Versailles Rive Droite", "2026-10-29T10:20:00.000Z"),
        _visit("Paris Saint-Lazare", "2026-10-29T10:10:00.000Z",
               "2026-10-29T10:13:00.000Z", status="delayed"),
        _visit("Paris Saint-Lazare", None),          # pas de départ (arrivée)
    ]), ("saint-lazare",))
    assert [d.destination for d in deps] == ["Paris Saint-Lazare", "Versailles Rive Droite"]
    paris, versailles = deps
    assert paris.to_paris and not versailles.to_paris
    assert paris.delay_min == 3 and paris.mission == "PEBU" and paris.platform == "1"
    assert versailles.delay_min == 0


def test_parse_departures_reponse_vide_ou_inattendue():
    assert parse_departures({}, ("saint-lazare",)) == []
    assert parse_departures({"Siri": {"ServiceDelivery": {}}}, ()) == []


def test_parse_messages_disruptions_bulk_lignes_suivies_et_en_cours():
    """Format réel de ``disruptions_bulk/disruptions/v2`` (remplace general-message)."""
    def dis(did, severity, title, message, begin="20261228T060000", end="20261229T030000"):
        return {"id": did, "severity": severity, "cause": "PERTURBATION", "title": title,
                "message": message, "applicationPeriods": [{"begin": begin, "end": end}]}
    data = {"disruptions": [
        dis("a", "INFORMATION", "Ascenseur", "<p>Ascenseur hors service</p>"),
        dis("b", "BLOQUANTE", "Ligne L", "<p>Trafic&nbsp;interrompu</p>"),
        dis("c", "PERTURBEE", "Ligne L : travaux", "Plus tard",
            begin="20270125T223500", end="20270126T030000"),          # pas encore
        dis("d", "BLOQUANTE", "Ligne R", "Autre ligne"),
        dis("e", "PERTURBEE", "Ligne U", "<p>Ligne U Trafic perturbé</p>"),
    ], "lines": [
        {"id": "line:IDFM:C01740", "shortName": "L", "impactedObjects": [
            {"type": "line", "id": "line:IDFM:C01740", "disruptionIds": ["a", "c", "b"]},
            {"type": "stop_point", "id": "stop_point:IDFM:1", "disruptionIds": ["b"]}]},
        {"id": "line:IDFM:C01741", "impactedObjects": [
            {"type": "line", "disruptionIds": ["e", "inconnu"]}]},
        {"id": "line:IDFM:C01731", "impactedObjects": [
            {"type": "line", "disruptionIds": ["d"]}]},
    ], "lastUpdatedDate": "2026-12-28T20:11:04.431Z"}
    now = time.mktime((2026, 12, 28, 12, 0, 0, 0, 0, -1))
    msgs = parse_messages(data, {"C01740": "L", "C01741": "U"}, now)
    assert [(m.line, m.channel) for m in msgs] == [
        ("L", "Perturbation"), ("U", "Perturbation"), ("L", "Information")]
    assert msgs[0].text == "Ligne L : Trafic interrompu"     # HTML nettoyé, sans doublon
    assert msgs[1].text == "Ligne U Trafic perturbé"         # titre déjà dans le message
    assert msgs[0].is_disruption and not msgs[2].is_disruption
    assert parse_messages({}, {"C01740": "L"}, now) == []


def test_info_trafic_une_seule_requete_sur_la_route_disruptions_bulk(monkeypatch):
    feed = tf.TransitFeed("k", stop_area="1", lines={"C01740": "L", "C01741": "U"},
                          paris_words=("paris",))
    urls = []

    class Resp(io.BytesIO):
        headers = Message()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(req, timeout):
        urls.append(req.full_url)
        return Resp(b"{}")
    monkeypatch.setattr(tf.urllib.request, "urlopen", urlopen)
    feed._poll()
    assert [u for u in urls if "stop-monitoring" not in u] == [
        "https://prim.iledefrance-mobilites.fr/marketplace/disruptions_bulk/disruptions/v2"]
    assert not any("general-message" in u for u in urls)


def _dep(**kw):
    base = dict(when=1000.0, aimed=1000.0, destination="Paris Saint-Lazare", mission="",
                platform="", status="onTime", at_stop=False, to_paris=True)
    base.update(kw)
    return Departure(**base)


def test_libelles_ecrits_pas_seulement_colores():
    assert minutes_label(_dep(when=1000 + 9 * 60), 1000) == "9 min"
    assert minutes_label(_dep(when=1020), 1000) == "proche"
    assert minutes_label(_dep(at_stop=True), 1000) == "à quai"
    assert minutes_label(_dep(status="cancelled"), 1000) == "suppr."
    assert status_text(_dep(when=1180, status="delayed"))[0] == "retard +3 min"
    assert status_text(_dep(status="cancelled"))[0] == "supprimé"
    assert status_text(_dep())[0] == "à l'heure"


def test_lettre_de_ligne_et_abreviations():
    from modules.transit.transit_feed import line_id
    from modules.transit.transit_screen import short_destination
    assert line_id("STIF:Line::C01741:") == "C01741"
    visit = _visit("La Défense", "2026-10-29T10:16:00.000Z")
    visit["MonitoredVehicleJourney"]["LineRef"] = {"value": "STIF:Line::C01741:"}
    dep, = parse_departures(_stop_monitoring([visit]), ("saint-lazare", "la défense"),
                            {"C01740": "L", "C01741": "U"})
    assert dep.line == "U" and dep.to_paris
    assert short_destination("Paris Saint-Lazare") == "Paris St-Lazare"
    assert short_destination("Versailles Rive Droite") == "Versailles RD"


def test_prochain_train_pour_paris_a_l_arrivee_en_gare():
    """Accueil : temps avant l'ENTRÉE en gare du prochain St-Lazare (pas La Défense,
    pas un train supprimé ni déjà reparti)."""
    from modules.transit.transit_screen import arrival_label, next_arrival
    now = 10_000.0
    deps = [
        _dep(destination="Paris Saint-Lazare", when=now - 100, arrival=now - 160),  # parti
        _dep(destination="La Défense", when=now + 60, arrival=now + 30),
        _dep(destination="Paris Saint-Lazare", when=now + 300, arrival=now + 240,
             status="cancelled"),
        _dep(destination="Paris Saint-Lazare", when=now + 600, arrival=now + 540),
    ]
    dep = next_arrival(deps, "saint-lazare", now)
    assert dep is deps[3] and arrival_label(dep, now) == "9 min"
    assert arrival_label(_dep(at_stop=True), now) == "à quai"
    assert next_arrival([], "saint-lazare", now) is None


# ------------------------------------------------- rythme calé sur le quota PRIM
import io  # noqa: E402
import urllib.error  # noqa: E402
from email.message import Message  # noqa: E402

from modules.transit import transit_feed as tf  # noqa: E402

NOON = time.mktime((2026, 10, 30, 12, 0, 0, 0, 0, -1))
NIGHT = time.mktime((2026, 10, 30, 3, 0, 0, 0, 0, -1))


def _feed():
    return tf.TransitFeed("k", stop_area="1", lines={}, paris_words=("paris",))


def _headers(remaining, reset, retry=None):
    h = Message()
    h["x-ratelimit-remaining-day"] = str(remaining)
    h["ratelimit-reset"] = str(reset)
    if retry is not None:
        h["retry-after"] = str(retry)
    return h


def test_intervalle_reparti_sur_le_quota_restant(monkeypatch):
    feed = _feed()
    assert feed.next_delay(NOON) == 60                     # quota inconnu : plancher
    monkeypatch.setattr(tf.time, "time", lambda: NOON)
    feed._note_quota(tf.STOP_PATH, _headers(540, 13 * 3600))
    assert feed.next_delay(NOON) == 13 * 3600 / 500       # 500 hors réserve → 93,6 s
    feed._note_quota(tf.STOP_PATH, _headers(5000, 3600))
    assert feed.next_delay(NOON) == 60                     # jamais sous le plancher
    feed._note_quota(tf.STOP_PATH, _headers(tf.QUOTA_RESERVE, 3600))
    assert feed.next_delay(NOON) == 3605                   # réserve : attente remise à zéro
    assert feed.next_delay(NIGHT) == 15 * 60               # nuit : 1 relevé / 15 min


def test_quota_epuise_plus_de_requete_jusqu_a_la_remise_a_zero(monkeypatch):
    feed = _feed()
    calls = []

    def urlopen(req, timeout):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests",
                                     _headers(0, 7200, retry=7200), io.BytesIO(b"{}"))
    monkeypatch.setattr(tf.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(tf.time, "time", lambda: NOON)
    feed._poll()
    assert len(calls) == 1
    assert feed.snapshot()["error"].startswith("quota du jour atteint, reprise à ")
    assert feed.next_delay(NOON) == 7205
    feed._poll()                                           # toujours bloqué : aucun appel
    assert len(calls) == 1
