"""Application d'affichage : fenêtre, boucle de rendu, routage des écrans.

L'app est **agnostique** des jeux : elle charge les écrans fournis par les
**modules** activés (voir `modules/`) et affiche celui que l'agent demande.

À chaque frame :
  1. événements Pygame (fermeture, clavier = boutons simulés, souris = tactile) ;
  2. actions des boutons GPIO (queue) ;
  3. messages réseau (queue) : changement d'écran, données, (dé)connexion ;
  4. l'écran courant redessine ses zones dynamiques (dirty rects) ;
  5. présentation à l'écran.

Rendu et mise à l'échelle :
  - Rendu toujours en 800x480 (résolution interne).
  - scale=1 : dessin direct + `pygame.display.update(dirty)` (optimal Pi).
  - --scale N : surface hors-écran agrandie à la présentation (test PC).
"""

from __future__ import annotations

import queue
import threading
import time

import pygame

from backlight import Backlight
from inputs import ACTION_BACK, ACTION_NEXT, InputManager
from modules import MODULES
from network import NetworkServer
from push_apns import PushSender
from remote_api import RemoteServer, RemoteState
from transition import IdleBanner, slide

DEFAULT_SCREEN = "default"


class App:
    def __init__(self, config, *, fullscreen, scale, monitor, debug, host, port,
                 auth_token="", ssl_context=None, remote_token=""):
        self.config = config
        self.width = config["display"]["width"]
        self.height = config["display"]["height"]
        self.fps = config["display"]["fps"]
        # Écran ouvert à la main et laissé sans appui : retour automatique (0 = jamais).
        self.idle_return = float(config["display"].get("idle_return_minutes", 5)) * 60
        self._last_input = time.monotonic()
        # Préavis du retour auto (bandeau + barre), puis glissement (cf. transition.py).
        self.idle_warning = float(config["display"].get("idle_warning_seconds", 10))
        self._idle_left: float | None = None      # secondes restantes, None = pas de préavis
        self._banner_shown = False
        self.scale = max(1, scale)
        self.fullscreen = fullscreen
        self.debug = debug

        # Exécution asynchrone des appels réseau (HTTP) hors de la boucle de
        # rendu : un worker produit un résultat, livré au thread principal.
        self._io_results: "queue.Queue[tuple]" = queue.Queue()

        # Affichage + polices seulement : `pygame.init()` ouvrirait aussi le
        # mixer (ALSA), jamais utilisé -> des milliers d'« underrun » par heure
        # dans le journal du Pi (usure de la carte SD).
        pygame.display.init()
        pygame.font.init()
        pygame.display.set_caption("Pi Display (simulateur écran 5\")")
        self._init_display(monitor)
        self.clock = pygame.time.Clock()
        self._banner = IdleBanner(self.width, self.height)
        self._debug_font = pygame.font.Font(None, 26)
        self.last_key = None

        # Queues alimentées par des threads (réseau) ou callbacks (GPIO).
        self.net_queue: "queue.Queue[dict]" = queue.Queue()
        self.action_queue: "queue.Queue[str]" = queue.Queue()

        # Serveur réseau + entrées physiques.
        self.server = NetworkServer(host, port, self.net_queue,
                                    auth_token=auth_token, ssl_context=ssl_context)
        self.server.start()
        self.inputs = InputManager(config, self.action_queue, debug)
        # Dernier payload `data` de l'agent par écran (vue de l'API télécommande).
        self.agent_data: dict[str, dict] = {}

        # Écrans disponibles, construits depuis les modules activés en config.
        self._build_screens(config.get("modules", {}))
        self.current = None

        # Verrou de contrôle manuel : quand l'utilisateur force un écran (bouton),
        # on ignore les « set_screen » réseau jusqu'à (re)connexion de l'agent ou
        # retour explicite au défaut.
        self.manual_screen: str | None = None
        # Dernier écran demandé par l'agent (même ignoré) : sert au badge « Rejoindre ».
        self.network_screen = DEFAULT_SCREEN
        # Agent (PC) connecté ? Utilisé par l'historique (nécessite le PC/LCU).
        self.agent_connected = False

        # Veille douce de l'écran quand le PC est absent (cf. backlight.py).
        self.backlight = Backlight(config.get("backlight", {}))

        # API télécommande (montre…) : état publié + actions remises à la boucle.
        self.remote_state = RemoteState()
        self.push = PushSender(config.get("push", {}))   # notifications montre (no-op si non configuré)
        self.remote = None
        remote_cfg = config.get("remote", {})
        if remote_cfg.get("enabled", False):
            try:
                self.remote = RemoteServer(host, remote_cfg.get("port", 8766),
                                           self.remote_state, self.net_queue,
                                           token=remote_token,
                                           assets=self._remote_asset,
                                           push_register=self.push.register)
                self.remote.start()
            except OSError as exc:
                print(f"[remote] API HTTP non démarrée : {exc}")

        self.running = False
        self.set_screen(DEFAULT_SCREEN)
        self._publish_remote()

    def _build_screens(self, modules_cfg: dict) -> None:
        self.screens = {}
        self.modules = {}
        self.enabled_modules = []
        for module in MODULES:
            if not (module.always_on or modules_cfg.get(module.name, True)):
                continue
            self.enabled_modules.append(module.name)
            # Le module d'abord : ses écrans le retrouvent via app.modules.
            self.modules[module.name] = module(self)
            for cls in module.screens:
                self.screens[cls.name] = cls(self)
        # Ordre du bouton « suivant » : les écrans marqués cycle=True.
        self.screen_order = [
            cls.name for module in MODULES for cls in module.screens
            if cls.name in self.screens and cls.cycle
        ]
        print(f"[app] Modules actifs : {self.enabled_modules}")

    # --------------------------------------------------------------- display
    def _init_display(self, monitor) -> None:
        if self.fullscreen:
            flags = pygame.FULLSCREEN
            window_size = (self.width, self.height)
        else:
            flags = 0
            window_size = (self.width * self.scale, self.height * self.scale)

        kwargs = {}
        if monitor is not None:
            kwargs["display"] = monitor

        self.window = pygame.display.set_mode(window_size, flags, **kwargs)
        self.window_size = window_size
        # Interface tactile : pas de curseur souris visible en plein écran (Pi).
        if self.fullscreen:
            pygame.mouse.set_visible(False)
        self.direct = (self.scale == 1)
        self.surface = self.window if self.direct else pygame.Surface((self.width, self.height))

    def present(self, dirty) -> None:
        if self.direct:
            if dirty:
                pygame.display.update(dirty)
        else:
            scaled = pygame.transform.scale(self.surface, self.window_size)
            self.window.blit(scaled, (0, 0))
            pygame.display.flip()

    # ---------------------------------------------------------------- écrans
    def set_screen(self, name: str, animate: bool = False) -> None:
        if name not in self.screens:
            print(f"[app] Écran inconnu ou module désactivé, ignoré : {name!r}")
            return
        if self.current is not None and self.current.name == name:
            return
        old = self.surface.copy() if animate and self.current is not None else None
        if self.current is not None:
            self.current.exit()
        self.current = self.screens[name]
        self.current.enter()
        self.current.draw_background(self.surface)
        self.current.draw(self.surface)
        if old is not None:
            slide(self, old, self.surface.copy())
        else:
            self.present([pygame.Rect(0, 0, self.width, self.height)])
        print(f"[app] Écran actif : {name}")

    def _next_screen(self) -> str:
        if not self.screen_order:
            return DEFAULT_SCREEN
        if self.current.name not in self.screen_order:
            return self.screen_order[0]
        idx = self.screen_order.index(self.current.name)
        return self.screen_order[(idx + 1) % len(self.screen_order)]

    # --------------------------------------------------------------- actions
    def do_action(self, action: str) -> None:
        if action == ACTION_BACK:
            self.manual_screen = DEFAULT_SCREEN
            self.set_screen(DEFAULT_SCREEN)
        elif action == ACTION_NEXT:
            target = self._next_screen()
            self.manual_screen = target
            self.set_screen(target)

    # ------------------------------------------------------ exécution async
    def async_call(self, fn, on_result) -> None:
        """Exécute `fn()` (appel réseau bloquant) dans un thread ; le résultat
        est livré à `on_result(res)` dans le thread principal (voir `_drain_io`)."""
        def worker():
            try:
                res = fn()
            except Exception as exc:
                print(f"[app] Appel async en échec : {exc}")
                res = None
            self._io_results.put((on_result, res))
        threading.Thread(target=worker, daemon=True).start()

    def _drain_io(self) -> None:
        while True:
            try:
                on_result, res = self._io_results.get_nowait()
            except queue.Empty:
                break
            try:
                on_result(res)
            except Exception as exc:
                print(f"[app] Livraison async en échec : {exc}")

    def joinable_screen(self) -> str | None:
        """Écran non-défaut proposé par l'agent, qu'on peut rejoindre depuis le
        défaut (après un retour manuel)."""
        n = self.network_screen
        if n != DEFAULT_SCREEN and n in self.screens:
            return n
        return None

    def join_screen(self) -> None:
        """Rejoint l'écran actuellement demandé par l'agent (clic badge)."""
        target = self.network_screen
        if target in self.screens and target != DEFAULT_SCREEN:
            self.manual_screen = None
            self.set_screen(self._route(target))

    def _idle_return_check(self) -> None:
        """Écran choisi à la main (serveur, météo, historique…) sans appui depuis
        `idle_return` : retour au mode auto = l'accueil, ou l'écran que l'agent montre
        (partie en cours). Les écrans menés par l'agent ne sont jamais rabattus."""
        self._idle_left = None
        if (self.idle_return <= 0 or self.manual_screen is None or self.current is None
                or self.current.name in (DEFAULT_SCREEN, self._idle_target())):
            return                          # déjà sur l'écran auto (ex. jeu Steam lancé)
        left = self.idle_return - (time.monotonic() - self._last_input)
        if left > 0:
            if left <= self.idle_warning:
                self._idle_left = left          # bandeau de préavis (dessiné dans `run`)
            return
        print(f"[app] {self.idle_return / 60:.0f} min sans appui : retour auto")
        self.manual_screen = None
        self.set_screen(self._idle_target(), animate=True)

    def _idle_target(self) -> str:
        return self._route(self.network_screen if self.network_screen in self.screens
                           else DEFAULT_SCREEN)

    def _draw_idle_banner(self, dirty):
        """Pose (ou retire) le bandeau de préavis par-dessus l'écran courant."""
        if self._idle_left is not None:
            label = ("Retour à l'accueil" if self._idle_target() == DEFAULT_SCREEN
                     else "Retour à l'écran du PC")
            self._banner_shown = True
            return dirty + [self._banner.draw(self.surface, self._idle_left,
                                              self.idle_warning, label)]
        if self._banner_shown:              # préavis annulé : on ré-affiche l'écran dessous
            self._banner_shown = False
            return dirty + [self._banner.rect]
        return dirty

    def _route(self, screen: str) -> str:
        """Vue par défaut d'un écran demandé par l'agent (cf. `Module.route_screen`)."""
        for module in self.modules.values():
            screen = module.route_screen(screen)
        return screen

    # --------------------------------------------------------------- boucles
    def _dispatch_touch(self, pos) -> None:
        """Traite un appui (souris ou tactile) à la position interne `pos`."""
        self._last_input = time.monotonic()
        if self.backlight.wake():
            return                    # appui de réveil : pas un clic à l'aveugle
        if self._idle_left is not None:
            self._idle_left = None
            return                    # « touchez pour rester » : pas un clic à l'aveugle
        action = self.current.handle_touch(pos)
        if action:
            self.last_key = f"tactile {pos} -> {action}"
            self.do_action(action)

    def _handle_pygame_events(self) -> None:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False

            elif event.type == pygame.KEYDOWN:
                self._last_input = time.monotonic()
                if event.key == pygame.K_ESCAPE:
                    self.last_key = "Échap -> retour"
                    self.do_action(ACTION_BACK)
                elif event.key == pygame.K_TAB:
                    self.last_key = "Tab -> écran suivant"
                    self.do_action(ACTION_NEXT)
                elif event.key == pygame.K_F1:
                    self.debug = not self.debug
                    self.last_key = f"F1 -> debug {'on' if self.debug else 'off'}"
                    if not self.debug:
                        self.current.draw_background(self.surface)
                        self.current.enter()
                        self.present([pygame.Rect(0, 0, self.width, self.height)])

            elif event.type == pygame.MOUSEBUTTONDOWN:
                # Souris (test PC). event.pos est en pixels fenêtre -> interne.
                x, y = event.pos
                self._dispatch_touch((x // self.scale, y // self.scale))

            elif event.type == pygame.FINGERDOWN:
                # Écran tactile (SDL2/kmsdrm) : event.x/y sont normalisés 0..1
                # de la fenêtre -> on les ramène aux coordonnées internes.
                self._dispatch_touch((int(event.x * self.width),
                                      int(event.y * self.height)))

    def _handle_actions(self) -> None:
        while True:
            try:
                action = self.action_queue.get_nowait()
            except queue.Empty:
                break
            self._last_input = time.monotonic()
            if not self.backlight.wake():
                self.do_action(action)

    def _handle_network(self) -> None:
        changed = False
        while True:
            try:
                msg = self.net_queue.get_nowait()
            except queue.Empty:
                break
            self._on_network(msg)
            changed = True
        if changed:
            self._publish_remote()

    def _publish_remote(self) -> None:
        snapshot = {"agent": self.agent_connected, "screen": self.network_screen}
        for module in self.modules.values():
            snapshot.update(module.remote_view())
        self.remote_state.publish(snapshot)

    def _remote_asset(self, module: str, name: str):
        """Fichier d'un module pour l'API (thread HTTP : cf. `Module.remote_asset`)."""
        owner = self.modules.get(module)
        return owner.remote_asset(name) if owner is not None else None

    def _on_remote_action(self, request) -> None:
        action = request.body.get("action")
        for module in self.modules.values():
            # Pi-side settings work with the PC off; everything else needs the agent.
            if not self.agent_connected and action not in module.offline_actions:
                continue
            answer = module.on_remote_action(request.body)
            if answer is not None:
                return request.reply(*answer)
        if not self.agent_connected:
            return request.reply(503, {"ok": False, "error": "PC non connecté"})
        request.reply(400, {"ok": False, "error": "action inconnue"})

    def _on_network(self, msg: dict) -> None:
        msg_type = msg.get("type")

        if msg_type == "_connected":
            # Nouvelle session : on repasse en auto et on annonce nos modules.
            self.manual_screen = None
            self.agent_connected = True
            self.server.send({"type": "hello", "modules": self.enabled_modules})
            for module in self.modules.values():
                module.on_connected()

        elif msg_type == "_disconnected":
            self.manual_screen = None
            self.agent_connected = False
            self.network_screen = DEFAULT_SCREEN
            self.agent_data.clear()
            for module in self.modules.values():
                module.on_disconnected()
            self.set_screen(DEFAULT_SCREEN)

        elif msg_type == "set_screen":
            screen = msg.get("screen", DEFAULT_SCREEN)
            # L'agent ré-affirme son écran à intervalles (heartbeat) : seul un
            # CHANGEMENT compte, sinon on rabattrait au défaut un écran ouvert à
            # la main (serveur, actus…) et on relancerait le bilan en boucle.
            if screen == self.network_screen:
                return
            self.network_screen = screen
            if screen == DEFAULT_SCREEN:
                self.manual_screen = None
            shown = self.manual_screen is None
            if shown:
                self.set_screen(self._route(screen))
            for module in self.modules.values():
                module.on_agent_screen(screen, shown)

        elif msg_type == "data":
            # L'agent ne pousse que les écrans « locaux » (queue/champselect/lol).
            # L'enrichissement (dossiers/icônes/splash) est fait par le Pi ;
            # l'historique/bilan viennent du store (alimenté par la synchro LCU).
            screen = msg.get("screen")
            payload = msg.get("payload", {})
            if screen in self.screens:
                if screen == DEFAULT_SCREEN and isinstance(payload, dict):
                    # Accueil : clés indépendantes (`playStatus` du bouton Jouer,
                    # `lobby`), envoyées séparément → fusionnées, pas remplacées.
                    self.agent_data[screen] = {**self.agent_data.get(screen, {}), **payload}
                else:
                    self.agent_data[screen] = payload
                self.screens[screen].update_data(payload)

        elif msg_type == "_remote_action":
            self._on_remote_action(msg["request"])

        else:
            # Messages propres à un jeu (store, bilans…) : au module concerné.
            for module in self.modules.values():
                if module.on_message(msg):
                    break

    def _draw_debug(self, dirty):
        rect = pygame.Rect(0, 0, 360, 58)
        self.current.clear_region(self.surface, rect)
        lines = [
            f"écran={self.current.name}  fps={int(self.clock.get_fps())}  manuel={self.manual_screen}",
            f"dernière entrée: {self.last_key or '-'}",
        ]
        y = 6
        for line in lines:
            surf = self._debug_font.render(line, True, (255, 230, 0))
            self.surface.blit(surf, (8, y))
            y += 26
        return (dirty or []) + [rect]

    def run(self) -> None:
        self.running = True
        try:
            while self.running:
                self._handle_pygame_events()
                self._handle_actions()
                self._handle_network()
                for module in self.modules.values():
                    module.tick()     # tâches périodiques (ex. scan LCU)
                self._drain_io()      # résultats des appels réseau asynchrones
                self.backlight.tick(self.agent_connected)
                self._idle_return_check()

                dirty = self._draw_idle_banner(self.current.draw(self.surface) or [])
                if self.debug:
                    dirty = self._draw_debug(dirty)
                self.present(dirty)
                self._banner.restore(self.surface)

                self.clock.tick(self.fps)
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        self.backlight.restore()
        self.server.stop()
        if self.remote is not None:
            self.remote.stop()
        pygame.quit()
        print("[app] Arrêt.")
