"""Alertes envoyées au joueur : ntfy et webhook Discord.

Ces envois vont vers les services que le joueur a choisis, JAMAIS vers Codawar : un
domaine Codawar est refusé, comme toute adresse privée ou locale (le serveur est
partagé entre plusieurs comptes, un compte ne doit pas lui faire appeler le réseau
interne). La cible est vérifiée à l'enregistrement puis à chaque envoi.
"""

import ipaddress
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from . import config

KINDS = ("ntfy", "discord")
NTFY_DEFAULT = "https://ntfy.sh"
DISCORD_HOSTS = {"discord.com", "discordapp.com", "ptb.discord.com", "canary.discord.com"}
USER_AGENT = "codawar-pixel-studio-alerts"
TIMEOUT = 10


class NotifyError(ValueError):
    """Cible d'alerte refusée (message lisible par l'utilisateur)."""


def clean_target(kind, raw):
    """URL https normalisée d'une cible, "" si vide ; NotifyError si elle est refusée.

    ntfy accepte un sujet seul (« mon-sujet » -> https://ntfy.sh/mon-sujet).
    """
    s = (raw or "").strip()
    if not s:
        return ""
    if kind == "ntfy" and "://" not in s and "/" not in s:
        s = f"{NTFY_DEFAULT}/{s}"
    u = urlparse(s)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host:
        raise NotifyError("adresse https:// attendue")
    if u.username or u.password or u.port not in (None, 443):
        raise NotifyError("adresse sans identifiants ni port")
    if _is_codawar(host):
        raise NotifyError("les alertes ne partent jamais vers Codawar")
    if kind == "discord":
        if host not in DISCORD_HOSTS or not u.path.startswith("/api/webhooks/"):
            raise NotifyError("webhook Discord attendu (https://discord.com/api/webhooks/…)")
    elif kind == "ntfy":
        topic = u.path.strip("/")
        if not topic or "/" in topic:
            raise NotifyError("sujet ntfy attendu (ex. https://ntfy.sh/mon-sujet)")
    else:
        raise NotifyError("type d'alerte inconnu")
    return s


def clean_config(raw):
    """Réglages d'alerte validés : {"ntfy": url, "discord": url}."""
    raw = raw if isinstance(raw, dict) else {}
    return {k: clean_target(k, raw.get(k)) for k in KINDS}


def _is_codawar(host):
    return host == config.CODAWAR_HOST or host.endswith(".coda.school")


def _public_host(host):
    """Vrai si toutes les adresses du nom sont publiques (pas de réseau interne)."""
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


def _request(kind, url, title, message, priority):
    if kind == "ntfy":
        u = urlparse(url)
        # publication JSON : titre et accents sans souci d'encodage des en-têtes
        endpoint = f"{u.scheme}://{u.hostname}/"
        body = {"topic": u.path.strip("/"), "title": title[:250], "message": message[:3500],
                "priority": priority, "tags": ["warning"] if priority >= 4 else []}
    else:
        endpoint = url
        body = {"content": f"**{title}**\n{message}"[:1900], "allowed_mentions": {"parse": []}}
    return urllib.request.Request(endpoint, data=json.dumps(body).encode("utf-8"), method="POST",
                                  headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})


def deliver(kind, url, title, message, priority=3):
    """Envoie une alerte ; renvoie None si elle est partie, sinon le message d'erreur."""
    try:
        url = clean_target(kind, url)  # revalidé : la cible a pu être enregistrée avant une règle
    except NotifyError as e:
        return str(e)
    if not url:
        return "non configuré"
    host = urlparse(url).hostname
    if not _public_host(host):
        return f"{host} : adresse non publique ou introuvable"
    try:
        with urllib.request.urlopen(_request(kind, url, title, message, priority), timeout=TIMEOUT) as r:
            r.read(1024)
        return None
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"
    except (urllib.error.URLError, OSError) as e:
        return str(getattr(e, "reason", e))


class Notifier:
    """Alertes par compte, avec anti-répétition : une même alerte au plus une fois par `every` s."""

    def __init__(self, store, journal):
        self.store = store
        self.journal = journal
        self._lock = threading.Lock()
        self._last = {}  # (uid, clé) -> dernier envoi

    @staticmethod
    def targets(user):
        cfg = ((user or {}).get("prefs") or {}).get("notify") or {}
        return {k: cfg.get(k) for k in KINDS if cfg.get(k)}

    def send(self, uids, key, title, message, every=600, priority=3):
        """Prévient chaque compte de `uids` qui a configuré une cible (en tâche de fond)."""
        now = time.time()
        for uid in {u for u in uids if u}:
            user = self.store.users.get(uid)
            targets = self.targets(user)
            if not targets:
                continue
            with self._lock:
                if now - self._last.get((uid, key), 0) < every:
                    continue
                self._last[(uid, key)] = now
            threading.Thread(target=self._send_all, args=(uid, targets, title, message, priority),
                             daemon=True).start()

    def _send_all(self, uid, targets, title, message, priority):
        for kind, url in targets.items():
            err = deliver(kind, url, title, message, priority)
            if err:
                self.journal.log_throttled(("notify", uid, kind), f"Alerte {kind} non envoyée : {err}",
                                           "warning", every=3600, to=(f"u:{uid}",))

    def test(self, user):
        """Envoi de test immédiat : {type: None si ok, sinon erreur}."""
        targets = self.targets(user)
        return {kind: deliver(kind, url, "Codawar Pixel Studio", "Test d'alerte : ça marche.")
                for kind, url in targets.items()}
