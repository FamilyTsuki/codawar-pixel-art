"""Configuration : variables d'environnement et constantes.

Lu à l'import : le fichier .env doit être chargé avant (voir server.py).
"""

import os


def _env_int(name, default):
    return int(os.environ.get(name, str(default)))


def _env_flag(name, default="0"):
    return os.environ.get(name, default) == "1"


BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_FILE = os.path.join(BASE, "data", "state.json")
INDEX_FILE = "/index.html"

# ---------------------------------------------------------------- Serveur web
PORT = _env_int("PORT", 5055)
HOST = os.environ.get("HOST", "127.0.0.1")  # mettre 0.0.0.0 en conteneur (derrière Cosmos)
MAX_BODY = 20 * 1024 * 1024  # 20 Mo par requête

# ---------------------------------------------------------------- Sécurité
PEPPER = os.environ.get("AUTH_PEPPER", "").encode()  # secret serveur ajouté au mot de passe
COOKIE_SECURE = _env_flag("COOKIE_SECURE")              # 1 derrière HTTPS (Cosmos)
SESSION_TTL = _env_int("SESSION_TTL_DAYS", 30) * 86400
PBKDF2_ROUNDS = 200_000
MIN_PW = 8
MIN_USERNAME = 3
LOGIN_WINDOW = 900        # fenêtre de comptage des échecs de connexion (15 min)
LOGIN_MAX_FAILS = 10      # échecs tolérés dans la fenêtre
LOGIN_SLOWDOWN = 0.3      # pause avant chaque tentative (anti force brute)

# ---------------------------------------------------------------- Stockage
PG_DSN = os.environ.get("CODAWAR_PG", "dbname=codawar")
PG_RETRIES = _env_int("CODAWAR_PG_RETRIES", 15)  # la base peut démarrer après l'app (~30 s)
PG_RETRY_DELAY = 2

# ---------------------------------------------------------------- Site Codawar
CODAWAR_HOST = "codawar.coda.school"
# API REST du site (remplace telefunc depuis la mise à jour de fin 2026) :
# GET {API_PREFIX}<chemin> ; succès = JSON brut, refus = {"code", "message"}. Lecture seule.
API_PREFIX = "/api/v1"
INVITE_TTL = 7 * 24 * 3600   # durée de validité d'un lien d'invitation (s)
TD_CACHE_TTL = 120        # cache de l'état Tower Defense (s)
TD_HORIZON_DAYS = 45      # un achat Tower Defense doit se rembourser en ce nombre de jours
LOOT_CACHE_TTL = 120      # cache de la page /coffres (s)

# Lecture seule : au plus une lecture de chaque canvas par minute (tous appelants confondus).
MIN_READ_INTERVAL = _env_int("MIN_READ_INTERVAL", 60)
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko)"
CANVASES_CACHE_TTL = 60
DEFAULT_COOKIE = os.environ.get("CODAWAR_COOKIE", "")
DEFAULT_CANVAS = "playtest-sandbox"
ZONE_SIZE = 100

# ---------------------------------------------------------------- Moteur
LOG_SIZE = 300
PERSIST_INTERVAL = 10                                   # sauvegarde de l'état d'exécution
STATS_INTERVAL = _env_int("STATS_INTERVAL", 60)         # relecture pour construire les stats 24/24
SNAPSHOT_INTERVAL = _env_int("SNAPSHOT_INTERVAL", 300)  # instantané du canvas pour le timelapse
SNAPSHOT_KEEP = _env_int("SNAPSHOT_KEEP", 3000)         # nb max d'instantanés gardés par canvas
ALERT_VANDAL_EVERY = _env_int("ALERT_VANDAL_EVERY", 600)  # même calque attaqué : 1 alerte / 10 min
# Rappels (coffres, crédits, Tower Defense) : prévus sur la dernière lecture, confirmés par une relecture
REMINDER_TICK = 60               # vérification des rappels (s), sans requête si rien n'est dû
REMINDER_REFRESH = 30 * 60       # relecture de fond des coffres / du TD d'un compte (s)
REMINDER_CONFIRM = 60            # âge max de la lecture qui confirme un rappel (s)
REMINDER_TD_BEFORE = 30 * 60     # prévenir 30 min avant le plafond de rendement TD
REMINDER_CREDITS_EVERY = 6 * 3600  # crédits au plafond : 1 rappel / 6 h par canvas

DEFAULT_SETTINGS = {
    "cookie": DEFAULT_COOKIE,
    "canvas": DEFAULT_CANVAS,
    "guardInterval": 60,      # relecture du canvas par la surveillance (min. MIN_READ_INTERVAL)
    "order": "rows",          # rows | random | borders : ordre conseillé des pixels à poser
    "vandalThreshold": 12,    # pixels écrasés d'un coup sur un calque actif = alerte
}

# ---------------------------------------------------------------- Mise à jour auto (git pull)
AUTO_PULL = _env_flag("AUTO_PULL")
AUTO_PULL_INTERVAL = _env_int("AUTO_PULL_INTERVAL", 300)
AUTO_PULL_BRANCH = os.environ.get("AUTO_PULL_BRANCH", "main")
