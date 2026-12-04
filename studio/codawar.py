"""Client HTTP du site Codawar (API REST /api/v1), en LECTURE SEULE.

Règle Codawar : aucun programme ne doit poser de pixel, réclamer de coffre, ouvrir de
lootbox ni jouer au Tower Defense à la place du joueur. Ce client ne sait donc envoyer
que des GET : toute autre méthode est refusée avant d'atteindre le réseau.
"""

import http.client
import json
import threading
import time
from urllib.parse import quote

from . import config

COOKIE_NAME = "codawar_session"
SESSION_EXPIRED = "SESSION_EXPIRED"          # code historique, attendu par le moteur
SERVER_UNAVAILABLE = "SERVER_UNAVAILABLE"    # 5xx : comme le client du site
HUMAN_CHECK = "HUMAN_CHECK"                  # vérification « humain » demandée par l'équipe
ALLOWED_METHODS = frozenset({"GET"})


def normalize_cookie(raw):
    """Nettoie un cookie collé par l'utilisateur et renvoie la valeur d'en-tête Cookie.

    Tolère : guillemets autour, préfixe « Cookie: » collé depuis les outils développeur,
    clé absente (valeur seule), espaces et sauts de ligne. Champ vide = efface le cookie.
    Lève ValueError avec un message simple si le cookie est inutilisable.
    """
    s = (raw or "").strip()
    if not s:
        return ""  # champ vidé volontairement
    if s[:7].lower() == "cookie:":  # en-tête collé entier
        s = s[7:].strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":  # guillemets autour
        s = s[1:-1].strip()
    s = " ".join(s.split())  # supprime sauts de ligne / tabulations
    if not s:
        raise ValueError("cookie vide")
    if "=" not in s:  # l'utilisateur a collé seulement la valeur
        s = f"{COOKIE_NAME}={s}"
    if f"{COOKIE_NAME}=" not in s:
        raise ValueError(f"cookie invalide : il doit contenir « {COOKIE_NAME}= »")
    return s


def seg(value):
    """Segment de chemin d'URL encodé (identifiant de canvas…)."""
    return quote(str(value), safe="")


class CodawarClient:
    """Appels à l'API REST avec une connexion HTTPS persistante par thread.

    Chaque appel renvoie la même forme qu'avant la migration :
      {"status": "success", "value": <JSON>}
      {"status": "rejected", "code": ..., "message": ..., "httpStatus": ...}  refus du serveur
      {"status": "error", "message": ...[, "code": ...]}                     réseau / 5xx
    """

    def __init__(self, host=config.CODAWAR_HOST):
        self.host = host
        self._local = threading.local()
        self.halted = None      # raison de l'arrêt (vérification demandée par l'équipe), sinon None
        self.on_halt = None     # fn(raison) : prévenir les joueurs
        self.on_expired = None  # fn(cookie) : session Codawar expirée

    def halt(self, reason):
        """Coupe toutes les lectures : on ne contourne jamais une vérification Codawar."""
        first = not self.halted
        self.halted = reason
        if first:
            print(f"codawar: lectures arrêtées — {reason}", flush=True)
            _call(self.on_halt, reason)

    def resume(self):
        self.halted = None

    def get(self, path, cookie, timeout=15):
        return self.request("GET", path, cookie, timeout=timeout)

    def request(self, method, path, cookie, timeout=15):
        if method.upper() not in ALLOWED_METHODS:
            raise ReadOnlyViolation(f"{method} {path} refusé : l'outil est en lecture seule")
        if self.halted:
            return {"status": "error", "code": HUMAN_CHECK, "message": self.halted}
        headers = {
            "Accept": "application/json",
            "Origin": f"https://{self.host}",
            "Referer": f"https://{self.host}/",
            "Cookie": cookie,
            "User-Agent": config.USER_AGENT,
            "Connection": "keep-alive",
        }
        res = self._fetch(method, config.API_PREFIX + path, headers, timeout)
        if res.get("code") == SESSION_EXPIRED:
            _call(self.on_expired, cookie)
        return res

    def _fetch(self, method, url, headers, timeout):
        for attempt in range(2):  # 2e essai si la connexion réutilisée a été fermée
            try:
                return self._send(method, url, headers, timeout)
            except TimeoutError as e:
                self._reset_connection()
                return _error(str(e))
            except (http.client.HTTPException, OSError) as e:
                self._reset_connection()
                if attempt == 1:
                    return _error(str(e))
            except Exception as e:  # réponse illisible, etc.
                return _error(str(e))

    def _send(self, method, url, headers, timeout):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._local.conn = http.client.HTTPSConnection(self.host, timeout=timeout)
        conn.timeout = timeout
        conn.request(method, url, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            payload = None
        if 200 <= resp.status < 300:
            return {"status": "success", "value": payload}
        p = payload if isinstance(payload, dict) else {}
        code = p.get("code") if isinstance(p.get("code"), str) else ""
        message = p.get("message") if isinstance(p.get("message"), str) else ""
        if HUMAN_CHECK in code.upper():
            self.halt("vérification demandée par Codawar : réponds-y sur le site, puis recolle ton cookie")
        if resp.status >= 500:
            return {"status": "error", "code": code or SERVER_UNAVAILABLE, "httpStatus": resp.status,
                    "message": message or f"HTTP {resp.status}: {resp.reason}"}
        if resp.status == 401 or code == "unauthenticated":
            code = SESSION_EXPIRED
            message = message or "session Codawar expirée : reconnectez-vous et recollez le cookie"
        elif resp.status == 429 and not code:
            code = "RATE_LIMITED"
        return {"status": "rejected", "code": code or f"HTTP_{resp.status}", "httpStatus": resp.status,
                "message": message or f"HTTP {resp.status}: {resp.reason}"}

    def _reset_connection(self):
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        self._local.conn = None

    # -- raccourcis
    def canvas(self, cookie, canvas, timeout=30):
        """Canvas complet : pixels (format packed), zones, wallet, closure…"""
        return self.get(f"/canvases/{seg(canvas)}", cookie, timeout=timeout)

    def me(self, cookie):
        """Joueur connecté : nickname, role, ban, timeout, mustAcceptRules…"""
        return self.get("/me", cookie)


class ReadOnlyViolation(RuntimeError):
    """Tentative d'envoyer à Codawar autre chose qu'une lecture (GET)."""


def _call(hook, *args):
    """Appelle un crochet sans laisser une erreur d'alerte casser une lecture."""
    if hook:
        try:
            hook(*args)
        except Exception as e:
            print(f"codawar hook: {e}", flush=True)


def _error(message):
    return {"status": "error", "message": message}


class CanvasDirectory:
    """Liste des canvas accessibles + pseudo Codawar associé à chaque cookie.

    Les pseudos servent à ne pas prendre les pixels de nos propres comptes pour une attaque.
    """

    def __init__(self, client, ttl=config.CANVASES_CACHE_TTL):
        self.client = client
        self.ttl = ttl
        self._cache = {"t": 0, "list": None}
        self._nick = {}  # cookie -> pseudo Codawar

    def our_names(self):
        return {n for n in self._nick.values() if n}

    def nickname(self, cookie):
        return self._nick.get(cookie)

    def list(self, cookie, canvas=None):
        """Liste GET /canvases (cache partagé) ; apprend au passage le pseudo du cookie."""
        if cookie not in self._nick:
            self._learn_nickname(cookie)
        if self._cache["list"] and time.time() - self._cache["t"] < self.ttl:
            return self._cache["list"]
        res = self.client.get("/canvases", cookie)
        found = _parse_canvases(res.get("value")) if res.get("status") == "success" else None
        if found is None:
            return self._cache["list"]
        self._cache.update(t=time.time(), list=found)
        return found

    def learn_async(self, cookie, canvas=None):
        """Apprend le pseudo d'un cookie en tâche de fond."""
        threading.Thread(target=self.list, args=(cookie, canvas), daemon=True).start()

    def _learn_nickname(self, cookie):
        try:
            res = self.client.me(cookie)
        except Exception:
            return
        if res.get("status") == "success":
            if (res.get("value") or {}).get("humanCheck"):
                self.client.halt("vérification demandée par Codawar : réponds-y sur le site, puis recolle ton cookie")
            nick = (res.get("value") or {}).get("nickname")
            if isinstance(nick, str) and nick:
                self._nick[cookie] = nick[:40]


def _parse_canvases(value):
    if isinstance(value, dict):  # tolère {"canvases": [...]}
        value = value.get("canvases")
    if not isinstance(value, list):
        return None
    return [{"id": c["id"], "name": c.get("name") or c["id"], "archived": bool(c.get("isArchived")),
             "unlimited": bool(c.get("hasUnlimitedCredits"))}
            for c in value if isinstance(c, dict) and c.get("id")]
