# LolRemote — app Apple Watch (notifications du Pi)

Reçoit les notifications envoyées par le Pi (`pi_display/push_apns.py`) : pannes
du serveur (écran Serveur) et ami Steam qui lance le même jeu. À chaque
lancement, elle enregistre son jeton APNs auprès du Pi (`POST /push/register`,
`pi_display/remote_api.py`, port 8766). **Le lien montre ↔ League of Legends
(ready-check, sélection, partie, amis…) n'est plus ici : c'est le projet
NexusLink.** Le nom et les identifiants `fr.maxime.lolremote` sont gardés (fiche
App Store Connect, sujet APNs `[push] topic`).

**Aucun Mac** : GitHub Actions compile (`watch_app.yml`, à chaque push) puis
signe et envoie sur TestFlight (`watch_app_testflight.yml`, lancement manuel).
Compte Apple Developer **payant** requis (TestFlight).

Structure imposée par Apple : coquille iOS vide `LolRemote`
(`fr.maxime.lolremote`) qui embarque l'app montre seule `LolRemoteWatch`
(`fr.maxime.lolremote.watchkitapp`). Accès au Pi (Wi-Fi seul) : `Shared/`.
Icône : `gen_icon.py`.

## Une seule fois (depuis le PC Windows)
1. **Clé d'API** : appstoreconnect.apple.com → Utilisateurs et accès →
   Intégrations → API App Store Connect → Clés d'équipe → « + », accès
   **Admin**. Noter l'**ID de clé** et l'**ID de l'émetteur**, télécharger
   `AuthKey_XXXX.p8` (téléchargeable **une seule fois**).
2. **Signature** (identifiants d'app, certificat, profils → secret unique) :
   `.\.venv\Scripts\python watch_app\signing.py --key-id … --issuer-id … --key …\AuthKey_XXXX.p8`
   (lit `REMOTE_API_TOKEN` du `.env` ; tout reste dans `watch_app/signing/`, gitignoré).
3. **Secret GitHub** : dépôt → Settings → Secrets and variables → Actions →
   New repository secret, nom `WATCH_SIGNING`, coller (déjà dans le presse-papiers).
4. **Fiche de l'app** : App Store Connect → Apps → « + » Nouvelle app,
   plateforme **iOS**, identifiant de lot `fr.maxime.lolremote`, nom unique
   sur l'App Store, SKU libre.
5. Lancer **Actions → watch_app_testflight → Run workflow**.
6. App Store Connect → l'app → **TestFlight** → Test interne → créer un groupe,
   s'y ajouter. Sur l'iPhone : app **TestFlight** → installer ; l'app arrive sur
   la montre (sinon : app TestFlight de la montre).

## Ensuite
- Nouvelle version = relancer le workflow (build valable **90 jours**).
- Profils ou certificat expirés (1 an) / IP du Pi changée (`PI_URL` dans
  `signing.py`) : relancer `signing.py`, remplacer le secret. (Nouvelle cible : rien à faire,
  la CI crée identifiants et profils, `ci_profiles.py`.)
- Au 1er lancement : accepter l'accès au **réseau local**.
