"""Coffres, lootboxes, bits et inventaire : LECTURE SEULE.

GET /lootbox (bits, coffres, inventaire, prix…) + GET /me (joueur). Réclamer un coffre,
ouvrir une lootbox ou utiliser un outil se fait à la main sur le site (règle Codawar).
"""

import threading
import time

from .. import config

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
    def __init__(self, client, store, journal):
        self.client = client
        self.store = store
        self.journal = journal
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
