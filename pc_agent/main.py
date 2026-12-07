"""Point d'entrée de l'agent PC.

Usages :
    python main.py                       # détection réelle (via les Sources)
    python main.py --simulate            # scénario simulé complet (sans jeu)
    python main.py --simulate --scenario champselect|game|aram|queue|postgame

L'agent est **agnostique** : il interroge les Sources des modules activés (le Pi
annonce lesquels à la connexion). Chaque tick, la première Source « active »
gagne et son écran + données sont envoyés ; sinon on affiche l'écran par défaut.
Ajouter un jeu = ajouter une Source (voir `sources/`).
"""

from __future__ import annotations

import argparse
import os
import ssl
import threading
import time
import tomllib
import traceback
from pathlib import Path

from dotenv import load_dotenv

from sender import Sender, msg_data, msg_set_screen
from sources import SOURCES

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config.toml"
REPO_ROOT = ROOT.parent          # racine du dépôt
ENV_PATH = REPO_ROOT / ".env"    # .env à la racine du dépôt
DEFAULT_SCREEN = "default"
# Intervalle du heartbeat (s) : ré-affirme l'écran courant pour prouver le lien
# et forcer la reconnexion après une coupure (veille). Cf. run_real.
HEARTBEAT_SECONDS = 10
# Un changement LCU arrive en rafale (plusieurs événements) : après un réveil on
# attend ce délai pour les regrouper en un seul tour (≤ ~20 lectures REST/s).
COALESCE_SECONDS = 0.05


def load_auth_token() -> str:
    """Jeton partagé Pi <-> agent (DISPLAY_AUTH_TOKEN), lu dans .env.

    Vide = authentification désactivée (doit correspondre au réglage du Pi).
    """
    load_dotenv(ENV_PATH)
    return (os.getenv("DISPLAY_AUTH_TOKEN") or "").strip()


def build_client_ssl(config: dict) -> ssl.SSLContext | None:
    """Contexte TLS côté agent, ou None si TLS désactivé (`[pi] tls`).

    Épingle le certificat auto-signé du Pi (`cert_file`) : on vérifie que le
    serveur présente CE certificat précis, mais on ne vérifie pas le nom d'hôte
    (le certificat reste valable même si l'IP du Pi change).
    """
    pi = config["pi"]
    if not pi.get("tls", False):
        return None
    cert = Path(pi.get("cert_file", "certs/pi-display.crt"))
    if not cert.is_absolute():
        cert = REPO_ROOT / cert
    if not cert.exists():
        raise FileNotFoundError(
            f"TLS activé mais certificat du Pi introuvable ({cert}). "
            f"Copier le .crt généré sur le Pi (tools/gen_cert.py)."
        )
    ctx = ssl.create_default_context(cafile=str(cert))
    ctx.check_hostname = False   # certificat épinglé : on vérifie le cert, pas le nom
    return ctx


def parse_args():
    p = argparse.ArgumentParser(description="Agent PC (détection -> Pi).")
    p.add_argument("--simulate", action="store_true",
                   help="Scénario simulé, sans lancer de jeu.")
    p.add_argument("--scenario", default="full",
                   choices=["full", "champselect", "game", "aram", "queue", "home", "postgame", "steam"],
                   help="Scénario de simulation (défaut : full).")
    p.add_argument("--duration", type=int, default=None,
                   help="Durée d'une étape de simulation en secondes.")
    p.add_argument("--host", default=None, help="Surcharge l'hôte du Pi.")
    p.add_argument("--port", type=int, default=None, help="Surcharge le port du Pi.")
    p.add_argument("--config", default=str(CONFIG_PATH), help="Chemin du config.toml.")
    return p.parse_args()


def load_config(path: str) -> dict:
    """config.toml, complété par `config.local.toml` (même dossier, hors Git) : réglages
    propres à ce PC (TLS activé…), comme côté Pi."""
    with open(path, "rb") as f:
        config = tomllib.load(f)
    extra = Path(path).with_name("config.local.toml")
    if extra.exists():
        with open(extra, "rb") as f:
            for key, value in tomllib.load(f).items():
                if isinstance(value, dict) and isinstance(config.get(key), dict):
                    config[key] = {**config[key], **value}
                else:
                    config[key] = value
    return config


def run_real(url: str, config: dict, auth_token: str = "", ssl_context=None) -> None:
    interval = config["agent"]["update_interval"]
    sender = Sender(url, auth_token=auth_token, ssl_context=ssl_context)

    # Toutes les Sources connues sont instanciées ; `enabled` filtre lesquelles
    # sont réellement interrogées (selon ce que le Pi annonce via 'hello').
    sources = {name: cls(config) for name, cls in SOURCES.items()}
    state = {"enabled": None}  # None = tout activé tant que le Pi n'a rien dit
    # Réveil immédiat de la boucle (événement temps réel d'une Source) au lieu
    # d'attendre `interval` : écran de ready-check/sélection en ~50 ms.
    wake = threading.Event()
    # Dernier payload envoyé : un `data` identique n'est pas renvoyé. Remis à
    # None quand le Pi (re)dit `hello` ou qu'un envoi échoue (Pi à resservir).
    sent = {"payload": None}
    side_sent: dict[str, dict] = {}     # dernier message annexe par Source (cf. Source.side_message)

    def is_enabled(name: str) -> bool:
        return state["enabled"] is None or name in state["enabled"]

    def handle(message: dict):
        if message.get("type") == "hello":
            state["enabled"] = set(message.get("modules", []))
            sent["payload"] = None
            side_sent.clear()
            wake.set()
            print(f"[agent] Modules actifs (annoncés par le Pi) : {sorted(state['enabled'])}")
            return
        for name, src in sources.items():
            if is_enabled(name) and src.handle_request(message, sender):
                return

    sender.start_receiver(handle)
    for src in sources.values():
        src.start(wake.set)

    last_screen = None
    last_beat = 0.0
    print("[agent] Surveillance des modules... (Ctrl+C pour quitter)")
    try:
        while True:
            # Une réponse LCU inattendue ne doit jamais tuer l'agent (lancé caché,
            # rien ne le relancerait) : on journalise et on retente au tick suivant.
            wake.clear()   # un événement arrivé pendant ce tour en relance un autre
            try:
                result = None
                for name, src in sources.items():
                    if not is_enabled(name):
                        continue
                    result = src.poll()
                    if result is not None:
                        break
            except Exception:
                print("[agent] Erreur pendant la détection (ignorée) :")
                traceback.print_exc()
                time.sleep(interval)
                continue

            if result is not None:
                screen, payload = result
                if last_screen != screen:
                    sender.send_safe(msg_set_screen(screen))
                    last_screen = screen
                    sent["payload"] = None
                if payload is not None and (screen, payload) != sent["payload"]:
                    ok = sender.send_safe(msg_data(screen, payload))
                    sent["payload"] = (screen, payload) if ok else None
            else:
                if last_screen != DEFAULT_SCREEN:
                    sender.send_safe(msg_set_screen(DEFAULT_SCREEN))
                    last_screen = DEFAULT_SCREEN

            for name, src in sources.items():
                if not is_enabled(name):
                    continue
                try:
                    side = src.side_message()
                except Exception:
                    print(f"[agent] Erreur de la source {name} (ignorée) :")
                    traceback.print_exc()
                    continue
                if side is not None and side != side_sent.get(name):
                    if sender.send_safe(side):
                        side_sent[name] = side
                    else:
                        side_sent.pop(name, None)

            # Heartbeat : ré-affirme périodiquement l'écran courant même à l'idle
            # (menu, aucun changement d'écran). Sans ça, `send_safe` ne serait
            # jamais appelé au repos et la reconnexion après une veille ne se
            # déclencherait pas. Idempotent côté Pi (un set_screen identique au
            # précédent est ignoré, cf. App._on_network).
            now = time.monotonic()
            if now - last_beat >= HEARTBEAT_SECONDS:
                sender.send_safe(msg_set_screen(last_screen or DEFAULT_SCREEN))
                last_beat = now

            if wake.wait(interval):
                time.sleep(COALESCE_SECONDS)
    except KeyboardInterrupt:
        print("\n[agent] Arrêt demandé.")
    finally:
        sender.send_safe(msg_set_screen(DEFAULT_SCREEN))
        sender.close()


def main():
    args = parse_args()
    config = load_config(args.config)

    # Hôte du Pi : --host en priorité ; sinon, en simulation on vise le **local**
    # (test sur le PC) plutôt que l'IP du vrai Pi de la config (évite un échec de
    # connexion déroutant). En mode réel, on prend l'IP de la config.
    if args.host is not None:
        host = args.host
    elif args.simulate:
        host = "127.0.0.1"
    else:
        host = config["pi"]["host"]
    port = args.port if args.port is not None else config["pi"]["port"]
    ssl_context = build_client_ssl(config)
    scheme = "wss" if ssl_context else "ws"
    url = f"{scheme}://{host}:{port}"
    auth_token = load_auth_token()

    if args.simulate:
        from simulator import run_simulation
        run_simulation(url, interval=config["agent"]["update_interval"],
                       scenario=args.scenario, duration=args.duration,
                       auth_token=auth_token, ssl_context=ssl_context)
    else:
        run_real(url, config, auth_token, ssl_context)


if __name__ == "__main__":
    main()
