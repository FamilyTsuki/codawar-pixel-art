"""Tower Defense Codawar : CONSEILLER en lecture seule (GET /tower-defense).

Règle Codawar : aucun programme ne joue au Tower Defense à la place du joueur. Ce module
lit l'état, estime la force et propose quoi faire ; le joueur agit lui-même sur le site
(les vagues enchaînées natives du jeu restent permises).

Règles du jeu (lues dans le bundle client de Codawar) :
- rendement passif = yieldBasePerHour + yieldPerJalonPerHour x record (2 + 0,25 x jalon bits/h),
  plafonné à idleCapHours (12 h) sans collecte ;
- chaque Bug tué rapporte des bits, d'autant plus que la vague est haute, jusqu'à
  killBitsToday.maximumBits par jour ;
- la place des tourelles compte : un tir ne touche que la portion du chemin à portée
  (portée null = tout le trajet) ;
- fusion : 3 tourelles du même type et de la même note (2 en légendaire, mythique ou secret),
  note < 5, rareté « limitée » exclue ; la tourelle gardée prend la note suivante et le plus
  haut niveau des participantes, pour FUSION_PRICES[note] bits. L'API donne ses dégâts
  après fusion (nextStars) et après amélioration (nextLevel).

Le « cerveau » (Brain) apprend, par compte et par mode, quelle force bat quelle vague :
    vague w gagnée  <=>  P >= k x g^w
avec P = somme(DPS x longueur de chemin à portée) des tourelles posées. Sans jouer à la place
du joueur, on n'observe que ses records : chaque fois que le record monte entre deux lectures,
la nouvelle vague est notée gagnée avec la force du moment. Un achat qui fait passer la force
de P à P' vaut ln(P'/P)/ln(g) jalons, soit 6 bits/jour chacun.
"""

import collections
import math
import threading
import time

from .. import config
from .wallet import account_key

MAX_WAVE = 51  # vague finale d'un mode (record 51 = mode terminé)

# Constantes du jeu (bundle client Codawar)
YIELD_PER_JALON_H = 0.25
POWER_PER_LEVEL = 0.08
MAX_LEVEL = 50
MAX_STARS = 5
FUSION_PRICES = [0, 100, 200, 400, 800, 1600]  # prix d'une fusion vers la note i
FUSION_PAIR_RARITIES = {"legendary", "mythic", "secret"}  # 2 exemplaires au lieu de 3
LIMITED = "limited"
# chemin des Bugs (en tuiles) et emplacements des slots 1..10 (colonne, ligne)
PATH = [(0, 2.5), (20.5, 2.5), (20.5, 5.5), (3.5, 5.5), (3.5, 9.5), (24, 9.5)]
SLOTS = [(3, 0), (9, 0), (15, 0), (21, 3), (16, 6), (12, 6), (7, 6), (1, 6), (10, 10), (19, 10)]
MAP_W, MAP_H = 24, 11

G_DEFAULT = 1.18          # a priori : santé +12 %/vague, plus de Bugs et plus rapides
G_RANGE = (1.04, 1.45)
OBS_MAX = 300
HISTORY_MAX = 40
LAYOUT_MIN_GAIN = 0.01    # réorganisation conseillée au-delà de +1 % de force


def _normalize(data):
    """Le record est désormais par mode (records[selectedMode]) : recopié dans recordJalon."""
    if isinstance(data, dict):
        recs, mode = data.get("records"), data.get("selectedMode")
        if isinstance(recs, dict) and mode in recs:
            data["recordJalon"] = recs.get(mode) or 0
    return data


def _ts(iso):
    if not iso or not isinstance(iso, str):
        return None
    if iso.startswith("!Date:"):  # sérialisation telefunc des dates
        iso = iso[6:]
    try:
        from datetime import datetime
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------- géométrie
def _path_points(step=0.05):
    pts = []
    for (x1, y1), (x2, y2) in zip(PATH, PATH[1:]):
        n = max(1, int(round((abs(x2 - x1) + abs(y2 - y1)) / step)))
        pts += [(x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n) for i in range(n)]
    return pts, step


_PTS, _STEP = _path_points()
PATH_LENGTH = len(_PTS) * _STEP
_COV = {}


def coverage(slot, rng):
    """Longueur de chemin (tuiles) à portée d'une tourelle de portée `rng` sur le slot.

    rng None = portée « tout le trajet » : tout le chemin compte."""
    if not 1 <= (slot or 0) <= len(SLOTS):
        return 0.0
    if rng is None:
        return PATH_LENGTH
    key = (slot, round(rng, 2))
    if key not in _COV:
        cx, cy = SLOTS[slot - 1][0] + 0.5, SLOTS[slot - 1][1] + 0.5
        r2 = rng ** 2
        _COV[key] = sum(_STEP for x, y in _PTS if (x - cx) ** 2 + (y - cy) ** 2 <= r2)
    return _COV[key]


def _dps(t):
    return float(t.get("damagePerSecond") or 0)


def strength(t, slot, dps=None):
    """Contribution d'une tourelle posée sur `slot` (dps : valeur hypothétique, sinon actuelle)."""
    return (_dps(t) if dps is None else float(dps)) * coverage(slot, t.get("rangeTiles"))


def force(towers):
    """Force P de la défense posée."""
    return sum(strength(t, t["slot"]) for t in towers if t.get("slot") is not None)


def best_layout(towers, slots):
    """Affectation gloutonne tourelles -> slots qui maximise la force. {slot: tower}."""
    pairs = sorted(((strength(t, s), t["id"], s) for t in towers for s in slots), reverse=True)
    used_t, layout = set(), {}
    by_id = {t["id"]: t for t in towers}
    for sc, tid, s in pairs:
        if tid in used_t or s in layout or sc <= 0:
            continue
        layout[s] = by_id[tid]
        used_t.add(tid)
    return layout


def _level_gain(level):
    """Facteur de DPS d'un niveau de plus (puissance linéaire en niveau)."""
    return (1 + POWER_PER_LEVEL * level) / (1 + POWER_PER_LEVEL * (level - 1))


def _next_dps(t, key):
    """DPS donné par l'API après amélioration (nextLevel) ou fusion (nextStars), sinon None."""
    nxt = t.get(key)
    if isinstance(nxt, dict) and nxt.get("damagePerSecond") is not None:
        return float(nxt["damagePerSecond"])
    return None


def _name(t):
    return ((t.get("type") or {}).get("name")) or "tourelle"


# ---------------------------------------------------------------- cerveau
class Brain:
    """Modèle appris d'un compte : vague w gagnée <=> ln P >= lk + w ln g."""

    def __init__(self, raw=None):
        raw = raw or {}
        self.obs = collections.deque(raw.get("obs", []), maxlen=OBS_MAX)  # [P, vague, gagnée]
        self.history = collections.deque(raw.get("history", []), maxlen=HISTORY_MAX)
        self.last_record = raw.get("lastRecord")
        self.g, self.lk = G_DEFAULT, None
        self.fit()

    def to_raw(self):
        return {"obs": list(self.obs), "history": list(self.history), "lastRecord": self.last_record}

    def seen(self, p, record, now=None):
        """Lecture de l'état : un record qui monte = vague gagnée avec la force actuelle."""
        if record is None:
            return
        if self.last_record is None:
            if record > 0:  # première lecture : le record a été battu avec une force <= p
                self.observe(p, record, True)
        elif record > self.last_record:
            self.observe(p, record, True)
            self.history.append({"wave": record, "won": True, "frontier": True, "t": now or time.time()})
        self.last_record = record

    def observe(self, p, wave, won):
        if p > 0:
            self.obs.append([round(p, 2), wave, bool(won)])
            self.fit()

    def _bounds(self, lg):
        hi = min((math.log(p) - w * lg for p, w, won in self.obs if won), default=None)
        lo = max((math.log(p) - w * lg for p, w, won in self.obs if not won), default=None)
        return lo, hi

    def fit(self):
        if not self.obs:
            self.g, self.lk = G_DEFAULT, None
            return
        best = None
        g = G_RANGE[0]
        while g <= G_RANGE[1] + 1e-9:
            lg = math.log(g)
            lo, hi = self._bounds(lg)
            lk = (lo + hi) / 2 if lo is not None and hi is not None else (hi if lo is None else lo + 0.05)
            errors = sum(1 for p, w, won in self.obs if (math.log(p) - w * lg >= lk) != won)
            score = (errors, abs(g - G_DEFAULT))
            if best is None or score < best[0]:
                best = (score, g, lk)
            g += 0.005
        _, self.g, self.lk = best

    def waves(self, p):
        """Vague maximale prédite (continue) pour la force p, ou None sans données."""
        if self.lk is None or p <= 0:
            return None
        return (math.log(p) - self.lk) / math.log(self.g)

    def jalons(self, p, p2):
        """Jalons gagnés en passant de la force p à p2."""
        if p <= 0:
            return 3.0 if p2 > 0 else 0.0
        return max(0.0, math.log(p2 / p) / math.log(self.g))

    def lost_frontier(self, wave, p):
        """Déjà perdu cette vague avec une force au moins égale ? (observations de la v1)"""
        return any(not won and w == wave and pp >= p * 0.999 for pp, w, won in self.obs)


# ---------------------------------------------------------------- conseils
def fusion_groups(towers):
    """Fusions possibles : [(participantes, tourelle gardée, note visée)]."""
    groups = collections.defaultdict(list)
    for t in towers:
        if t.get("rarity") == LIMITED or (t.get("stars") or 0) >= MAX_STARS:
            continue
        groups[((t.get("type") or {}).get("id"), t.get("stars") or 0)].append(t)
    out = []
    for (_tid, stars), ts in groups.items():
        need = 2 if ts[0].get("rarity") in FUSION_PAIR_RARITIES else 3
        if len(ts) < need:
            continue
        # base : la plus forte posée (sinon la plus haut niveau) ; copies : réserve et petits niveaux d'abord
        base = max(ts, key=lambda t: (t.get("slot") is not None, t.get("level") or 1))
        copies = sorted((t for t in ts if t is not base),
                        key=lambda t: (t.get("slot") is not None, t.get("level") or 1))[:need - 1]
        parts = [base] + copies
        kept = next((t for t in parts if t.get("isStarter")), base)
        out.append((parts, kept, stars + 1))
    return out


def _fusion_option(parts, kept, stars, p, brain):
    placed = sorted((t for t in parts if t.get("slot") is not None),
                    key=lambda t: (-(t.get("level") or 1), t["slot"]))
    slot = kept.get("slot") or (placed[0]["slot"] if placed else None)
    highest = max(parts, key=lambda t: t.get("level") or 1)
    new_dps = _next_dps(highest, "nextStars")
    p2 = p
    if slot is not None and new_dps is not None:
        p2 = p - sum(strength(t, t["slot"]) for t in placed) + strength(highest, slot, new_dps)
    lost = [f"{_name(t)} niv. {t.get('level') or 1}" for t in parts if t is not kept]
    where = f"slot {slot}" if slot is not None else "réserve"
    return {"kind": "fusion", "cost": FUSION_PRICES[stars], "jalons": brain.jalons(p, p2) if p2 > p else 0.0,
            "label": f"Fusion {_name(kept)} → note {stars} ({where})",
            "detail": "disparaissent : " + ", ".join(lost) + " (améliorations perdues)"
                      + ("" if new_dps is not None else " · gain inconnu"),
            "ids": [t["id"] for t in parts]}


def advise(data, brain, horizon_days, keep_bits):
    """Conseils à appliquer à la main sur le site. Rien n'est envoyé au serveur.

    {"buy": achats classés par rentabilité, "layout": réorganisation ou None,
     "sell": tourelles de réserve inutiles, "farmWave": vague conseillée pour les kills}
    """
    towers = data.get("towers") or []
    placed = [t for t in towers if t.get("slot") is not None]
    reserve = [t for t in towers if t.get("slot") is None]
    p = force(placed)
    bits_per_jalon = YIELD_PER_JALON_H * 24 * horizon_days
    budget = (data.get("bitBalance") or 0) - keep_bits
    buy = []
    for t in placed:
        cost = t.get("upgradeCost")
        level = t.get("level") or 1
        if cost is None or level >= MAX_LEVEL:
            continue
        nxt = _next_dps(t, "nextLevel")
        gain = strength(t, t["slot"], nxt) if nxt is not None else strength(t, t["slot"]) * _level_gain(level)
        buy.append({"kind": "upgrade", "towerId": t["id"], "cost": cost,
                    "label": f"Améliorer {_name(t)} niv. {level + 1} (slot {t['slot']})",
                    "jalons": brain.jalons(p, p - strength(t, t["slot"]) + gain)})
    # meilleure affectation gratuite des tourelles aux slots possédés (sert aussi au slot à acheter)
    owned = set(data.get("ownedSlots") or [])
    best = best_layout(towers, sorted(owned)) if owned else {}
    p_best = sum(strength(t, s) for s, t in best.items())
    cost = data.get("nextSlotCost")
    left = [t for t in towers if t["id"] not in {b["id"] for b in best.values()}]
    if left and cost is not None and len(owned) < (data.get("maximumSlots") or 0):
        free = [s for s in range(1, len(SLOTS) + 1) if s not in owned]
        pick = max(((strength(t, s), s, t) for t in left for s in free), default=None,
                   key=lambda x: x[0])
        if pick and pick[0] > 0:  # gain compté après la réorganisation gratuite
            buy.append({"kind": "slot", "slot": pick[1], "cost": cost,
                        "label": f"Acheter le slot {pick[1]} pour {_name(pick[2])}",
                        "jalons": brain.jalons(max(p, p_best), max(p, p_best) + pick[0])})
    fusions = fusion_groups(towers)
    for parts, kept, stars in fusions:
        buy.append(_fusion_option(parts, kept, stars, p, brain))
    for o in buy:
        o["value"] = o["jalons"] * bits_per_jalon
        o["roi"] = o["value"] / o["cost"] if o["cost"] else 0
        o["affordable"] = o["cost"] <= budget
        o["payback"] = (o["cost"] / (o["jalons"] * YIELD_PER_JALON_H * 24)) if o["jalons"] > 0 else None
    buy.sort(key=lambda o: o["roi"], reverse=True)

    layout = None
    if (p > 0 and p_best > p * (1 + LAYOUT_MIN_GAIN)) or (p == 0 and p_best > 0):
        moves = [{"slot": s, "tower": _name(t), "level": t.get("level") or 1,
                  "from": t.get("slot")} for s, t in sorted(best.items()) if t.get("slot") != s]
        layout = {"gainPercent": round((p_best / p - 1) * 100, 1) if p else None,
                  "jalons": brain.jalons(p, p_best), "moves": moves}

    # réserve inutile : ni dans la meilleure affectation, ni candidate à une fusion
    useful = {t["id"] for t in best.values()} | {t["id"] for parts, _, _ in fusions for t in parts}
    same = collections.Counter(((t.get("type") or {}).get("id"), t.get("stars") or 0) for t in towers)
    sell = [{"towerId": t["id"], "label": f"{_name(t)} niv. {t.get('level') or 1}", "bits": t["recycleValue"],
             "note": "a des doubles : garde-la si tu vises une fusion"
                     if same[((t.get("type") or {}).get("id"), t.get("stars") or 0)] > 1 else ""}
            for t in reserve
            if t["id"] not in useful and t.get("recycleValue") is not None
            and not t.get("isStarter") and not t.get("isPermanent")]
    sell.sort(key=lambda o: -(o["bits"] or 0))
    record = data.get("recordJalon") or 0
    current = {t["slot"]: t for t in placed if t["slot"] in owned}
    target = best if layout else current  # en dessous de +1 % : on ne bouscule rien
    return {"buy": buy, "layout": layout, "sell": sell, "placement": placement(owned, current, target),
            # chaque Bug paie plus à vague haute : rejouer le record (vagues enchaînées du jeu)
            "farmWave": min(record, MAX_WAVE) if record else None}


def _brief(t, slot=None):
    if t is None:
        return None
    s = slot if slot is not None else t.get("slot")
    return {"id": t["id"], "name": _name(t), "level": t.get("level") or 1, "stars": t.get("stars") or 0,
            "sprite": (t.get("type") or {}).get("sprite"), "rarity": t.get("rarity"),
            "strength": round(strength(t, s)) if s is not None else None}


def placement(owned, current, target):
    """Disposition conseillée, slot par slot, à reproduire sur le site.

    action : keep (rien à faire), place (tourelle de la réserve), move (vient d'un autre slot),
    clear (remettre en réserve), empty (slot vide, rien à y mettre).
    """
    rows = []
    for s in sorted(owned):
        tgt, cur = target.get(s), current.get(s)
        if tgt is None:
            action = "clear" if cur is not None else "empty"
        elif cur is not None and tgt["id"] == cur["id"]:
            action = "keep"
        elif tgt.get("slot") is None:
            action = "place"
        else:
            action = "move"
        rows.append({"slot": s, "action": action, "target": _brief(tgt, s), "current": _brief(cur),
                     "from": tgt.get("slot") if tgt is not None else None})
    return rows


# ---------------------------------------------------------------- service
class TowerDefense:
    def __init__(self, client, store, journal, settings, runtime=None):
        self.client = client
        self.store = store
        self.journal = journal
        self.settings = settings  # callable -> réglages globaux
        self._lock = threading.Lock()
        self._cache = {}  # cookie -> (t, overview)
        self._brains = {k: Brain(v) for k, v in ((runtime or {}).get("td") or {}).items()}

    # -- persistance
    def to_runtime(self):
        with self._lock:
            return {"td": {k: b.to_raw() for k, b in self._brains.items()}}

    def brain(self, cookie, mode=None):
        """Cerveau d'un compte pour un mode (la difficulté dépend du mode)."""
        key = account_key(cookie) + (f":{mode}" if mode else "")
        with self._lock:
            if key not in self._brains:
                old = self._brains.get(account_key(cookie))  # cerveau v1, sans mode
                self._brains[key] = Brain(old.to_raw() if old else None)
            return self._brains[key]

    # -- lecture
    @staticmethod
    def _ok(res):
        return res.get("status") == "success"

    def overview(self, cookie, max_age=config.TD_CACHE_TTL):
        """État du Tower Defense d'un compte, ou None si illisible."""
        if not cookie:
            return None
        with self._lock:
            hit = self._cache.get(cookie)
        if hit and time.time() - hit[0] <= max_age:
            return hit[1]
        res = self.client.get("/tower-defense", cookie)
        if not self._ok(res) or not isinstance(res.get("value"), dict):
            return hit[1] if hit else None
        data = _normalize(res["value"])
        placed = [t for t in data.get("towers") or [] if t.get("slot") is not None]
        self.brain(cookie, data.get("selectedMode")).seen(force(placed), data.get("recordJalon"))
        with self._lock:
            self._cache[cookie] = (time.time(), data)
        return data

    # -- interface
    def snapshot(self, cookie, prefs=None):
        """État complet pour l'interface (None si illisible)."""
        data = self.overview(cookie)
        if not data:
            return None
        prefs = prefs or {}
        brain = self.brain(cookie, data.get("selectedMode"))
        towers = data.get("towers") or []
        p = force(towers)
        horizon = _num(prefs.get("tdHorizonDays"), config.TD_HORIZON_DAYS, 1, 365)
        keep = _num(prefs.get("tdKeepBits"), 0, 0, 10 ** 9)
        cap_at = _ts(data.get("idleCapReachedAt"))
        kills = data.get("killBitsToday") or {}
        with self._lock:
            history = list(brain.history)[-24:]
        pred = brain.waves(p)
        adv = advise(data, brain, horizon, keep)
        rnd = lambda o: {k: (round(v, 2) if isinstance(v, float) else v) for k, v in o.items()}  # noqa: E731
        return {
            "bits": data.get("bitBalance"),
            "pending": data.get("pendingBits"),
            "yieldPerHour": data.get("yieldPerHour"),
            "recordJalon": data.get("recordJalon"),
            "mode": data.get("selectedMode"),
            "totalPower": data.get("totalPower"),
            "totalDps": data.get("totalDamagePerSecond"),
            "idleCapHours": data.get("idleCapHours"),
            "capReached": bool(data.get("isIdleCapReached")),
            "capInSeconds": round(cap_at - time.time()) if cap_at else None,
            "readOnly": bool(data.get("isReadOnly")),
            "killBits": kills.get("bits"),
            "killBitsFull": kills.get("fullRateBits"),
            "killBitsMax": kills.get("maximumBits"),
            "speeds": data.get("speeds") or [1],
            "ownedSlots": data.get("ownedSlots") or [],
            "maximumSlots": data.get("maximumSlots"),
            "nextSlotCost": data.get("nextSlotCost"),
            "towers": [{
                "id": t["id"], "name": _name(t), "typeId": (t.get("type") or {}).get("id"),
                "rarity": t.get("rarity"), "level": t.get("level"), "slot": t.get("slot"),
                "stars": t.get("stars") or 0, "permanent": bool(t.get("isPermanent")),
                "dps": round(_dps(t)), "range": t.get("rangeTiles"), "upgradeCost": t.get("upgradeCost"),
                "recycleValue": t.get("recycleValue"), "effect": (t.get("type") or {}).get("effect"),
                "sprite": (t.get("type") or {}).get("sprite"),
                "strength": round(strength(t, t["slot"])) if t.get("slot") is not None else None,
            } for t in towers],
            "map": {"w": MAP_W, "h": MAP_H, "path": PATH, "slots": SLOTS},
            "brain": {
                "force": round(p),
                "growth": round(brain.g, 3),
                "predictedWave": round(pred, 1) if pred is not None else None,
                "observations": len(brain.obs),
                "frontierBlocked": brain.lost_frontier((data.get("recordJalon") or 0) + 1, p),
                "horizonDays": horizon,
                "keepBits": keep,
                "farmWave": adv["farmWave"],
                "bitsPerDay": round((data.get("yieldPerHour") or 0) * 24 + (kills.get("maximumBits") or 0)),
                "options": [rnd(o) for o in adv["buy"][:8]],
                "layout": rnd(adv["layout"]) if adv["layout"] else None,
                "placement": adv["placement"],
                "sell": adv["sell"][:8],
                "history": history,
            },
        }


def _num(v, default, lo, hi):
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return default
