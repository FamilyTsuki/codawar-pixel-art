"""Coffres, lootboxes, bits et outils de destruction (nouveautés Codawar).

Lecture : GET /lootbox (bits, coffres, inventaire, prix…) + GET /me (joueur).
Actions : POST /lootbox/daily-chest-claims, /hourly-chest-claims, /openings,
/batch-openings et POST /canvases/<id>/tools. Chaque action porte un requestId (UUID)
pour que le serveur ne l'applique qu'une fois même si on la renvoie.
"""

import threading
import time
import uuid

from .. import config
from ..codawar import seg
from .journal import audience

CHEST_PATHS = {"daily": "/lootbox/daily-chest-claims", "hourly": "/lootbox/hourly-chest-claims"}
CHEST_NAMES = {"daily": "coffre quotidien", "hourly": "coffre 2 h"}

ITEM_NAMES = {
    "pickaxe": "Pioche", "dynamite": "Dynamite", "bomb": "Bombe", "napalm": "Napalm", "nuke": "Nuke",
    "alliance-stone": "Pierre d'alliance", "mask-auto": "Masque auto", "fast-opening": "Ouverture rapide",
    "multi-opening": "Multi ouvertures", "pencil": "Crayon", "brush": "Pinceau", "line": "Trait", "text": "Texte",
}


def _rewards(value):
    """Gains d'une réponse : liste « rewards » ou, pour les lootboxes, runs[].stages[draws].rewards."""
    value = value or {}
    out = list(value.get("rewards") or [])
    for run in value.get("runs") or []:
        for st in (run or {}).get("stages") or []:
            if isinstance(st, dict) and st.get("kind") == "draws":
                out += st.get("rewards") or []
    return out


def describe_rewards(value):
    """Texte court des gains renvoyés par une ouverture."""
    parts = []
    for r in _rewards(value):
        if not isinstance(r, dict):
            continue
        item = r.get("itemId") or r.get("toolId") or r.get("towerTypeId") or r.get("kind")
        qty = r.get("quantity") or r.get("bits") or r.get("amount") or r.get("convertedBits")
        name = ITEM_NAMES.get(item, item or "?")
        parts.append(f"{name}{f' ×{qty}' if qty and qty != 1 else ''}")
    bits = (value or {}).get("bitsGained") or (value or {}).get("bonusBits")
    if bits:
        parts.append(f"{bits} bits")
    return ", ".join(parts) or "rien"


class LootService:
    def __init__(self, client, store, journal, pacer):
        self.client = client
        self.store = store
        self.journal = journal
        self.pacer = pacer  # cadence partagée avec les poses de pixels
        self._lock = threading.Lock()
        self._cache = {}  # cookie -> (t, {"overview": GET /lootbox, "player": GET /me})

    # -- lecture
    def overview(self, cookie, max_age=config.LOOT_CACHE_TTL):
        """{player, overview} (GET /me + GET /lootbox), ou None si illisible."""
        if not cookie:
            return None
        with self._lock:
            hit = self._cache.get(cookie)
        if hit and time.time() - hit[0] <= max_age:
            return hit[1]
        ov = self.client.get("/lootbox", cookie)
        if ov.get("status") != "success" or not isinstance(ov.get("value"), dict):
            return hit[1] if hit else None
        me = self.client.me(cookie)
        player = me.get("value") if me.get("status") == "success" else None
        if not isinstance(player, dict):
            player = (hit[1].get("player") if hit else None) or {}
        overview = ov["value"]
        boxes = [x for x in overview.get("lootboxes") or [] if isinstance(x, dict) and x.get("price") is not None]
        if "price" not in overview and boxes:  # l'interface affiche le prix d'une lootbox (palier le moins cher)
            overview["price"] = min(x["price"] for x in boxes)
        data = {"overview": overview, "player": player}
        with self._lock:
            self._cache[cookie] = (time.time(), data)
        return data

    def _forget(self, cookie):
        with self._lock:
            self._cache.pop(cookie, None)

    # -- actions
    def _post(self, cookie, path, body):
        res = self.client.post(path, body, cookie)
        self._forget(cookie)  # bits / inventaire ont changé
        return res

    def claim(self, cookie, kind):
        res = self._post(cookie, CHEST_PATHS[kind], {"requestId": str(uuid.uuid4())})
        if res.get("status") == "success":
            self.journal.log(f"{CHEST_NAMES[kind].capitalize()} ouvert : {describe_rewards(res.get('value'))}",
                             to=audience([cookie]))
        return res

    def open_lootboxes(self, cookie, many=False, tier=None):
        """Achète et ouvre une lootbox (ou une série) du palier `tier` (le moins cher par défaut)."""
        ov = (self.overview(cookie) or {}).get("overview") or {}
        boxes = [b for b in ov.get("lootboxes") or [] if isinstance(b, dict) and b.get("tier")]
        if tier is None and boxes:
            tier = min(boxes, key=lambda b: b.get("price") or 0)["tier"]
        if not tier:
            return {"status": "rejected", "code": "NO_LOOTBOX_TIER", "message": "palier de lootbox inconnu"}
        pu = ov.get("powerUps") or {}
        body = {"requestId": str(uuid.uuid4()), "tier": tier,
                # le site renvoie les bonus affichés : le serveur refuse si l'état a changé entre-temps
                "luckBonusPercent": (pu.get("luck") or {}).get("bonusPercent", 0),
                "allianceLuckPoints": pu.get("allianceLuckPoints", 0),
                "tagLuckPoints": pu.get("tagLuckPoints", 0)}
        res = self._post(cookie, "/lootbox/batch-openings" if many else "/lootbox/openings", body)
        if res.get("status") == "success":
            v = res.get("value") or {}
            self.journal.log(f"Lootbox{'es' if many else ''} ouverte{'s' if many else ''} : {describe_rewards(v)}",
                             to=audience([cookie]))
        return res

    def use_tool(self, cookie, canvas, tool, col, row):
        """Outil de destruction sur une case. allyOverwrite=False : on ne touche pas aux alliés.

        Un outil compte comme une pose pour Codawar : il passe par la cadence partagée,
        sinon il s'ajoute aux poses de la file dans la même seconde et le compte est exclu.
        """
        left = self.pacer.pause_remaining(cookie)
        if left:
            return {"status": "rejected", "code": "ACCOUNT_PAUSED",
                    "message": f"compte en pause {left} s (exclusion ou refus récent)"}
        if not self.pacer.wait_turn(cookie):
            return {"status": "rejected", "code": "PACED_OUT",
                    "message": "cadence maximale atteinte, réessaie dans un instant"}
        try:
            res = self._post(cookie, f"/canvases/{seg(canvas)}/tools",
                             {"toolId": tool, "column": int(col), "row": int(row), "requestId": str(uuid.uuid4())})
        finally:
            self.pacer.release(cookie)
        code = res.get("code") or ""
        if res.get("status") == "success":
            self.journal.log(f"{ITEM_NAMES.get(tool, tool)} utilisée en ({col}, {row}) sur « {canvas} »", "warning",
                             to=audience([cookie]))
        elif code == "STUDENT_TIMED_OUT":
            self.pacer.pause(cookie, config.TIMEOUT_PAUSE)
        elif code == "PLACEMENT_RATE_LIMITED":
            self.pacer.pause(cookie, 5)
        return res

    # -- coffres automatiques
    def loop(self):
        while True:
            time.sleep(config.LOOT_INTERVAL)
            try:
                self.claim_available()
            except Exception as e:
                print(f"loot: {e}", flush=True)

    def claim_available(self):
        """Ouvre les coffres des comptes qui ont coché le réglage, chacun avec SON cookie."""
        cookies = {u["cookie"] for u in self.store.users_with_cookie()
                   if u.get("cookie") and (u.get("prefs") or {}).get("autoChests")}
        for cookie in cookies:
            data = self.overview(cookie, max_age=0)
            ov = (data or {}).get("overview") or {}
            if ov.get("isTimedOut"):
                continue
            for kind in ("daily", "hourly"):
                if _chest_ready(ov.get(f"{kind}Chest"), ov.get("serverTime")):
                    res = self.claim(cookie, kind)
                    if res.get("status") != "success":
                        self.journal.log_throttled(("coffre", kind),
                                                   f"Coffre non ouvert ({kind}) : {res.get('code') or res.get('message')}",
                                                   "warning", every=3600, to=audience([cookie]))


def _chest_ready(chest, server_time):
    """Coffre ouvrable : isAvailable, ou date availableAt dépassée (heure serveur)."""
    if not isinstance(chest, dict):
        return False
    if chest.get("isAvailable"):
        return True
    if chest.get("remainingToday") == 0:
        return False
    at, now = _iso(chest.get("availableAt")), _iso(server_time) or time.time()
    return at is not None and at <= now


def _iso(v):
    if not isinstance(v, str):
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
