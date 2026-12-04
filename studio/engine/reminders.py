"""Rappels au joueur : coffre disponible, crédits au plafond, Tower Defense au plafond.

LECTURE SEULE : l'outil prévient, le joueur ouvre le coffre ou collecte lui-même sur le site.
Pour lire peu, chaque rappel est d'abord prévu à partir de la dernière lecture (date de
disponibilité du coffre, heure du plafond TD, solde projeté), puis confirmé par UNE relecture
juste avant d'alerter. Les crédits ne demandent aucune lecture : le solde est projeté
(1 crédit / 5 min) depuis la dernière lecture du canvas.

Réglages par compte : prefs.reminders = {"chests": bool, "credits": bool, "tdCap": bool}.
"""

import time
from datetime import datetime

from .. import config
from .journal import audience
from .wallet import MAX_CREDITS

CHEST_NAMES = {"daily": "Coffre quotidien", "hourly": "Coffre de 2 h"}


def _iso(v):
    if not isinstance(v, str):
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def chest_due(chest, now):
    """Coffre ouvrable d'après une lecture (éventuellement ancienne) : clé unique de cette ouverture, sinon None."""
    if not isinstance(chest, dict) or chest.get("remainingToday") == 0:
        return None
    at = chest.get("availableAt")
    if chest.get("isAvailable"):
        return at or "now"
    t = _iso(at)
    return at if t is not None and t <= now else None


def td_cap_due(data, now, before):
    """Heure du plafond TD si elle tombe dans moins de `before` s et qu'il y a des bits en attente."""
    if not data or data.get("isReadOnly") or not (data.get("pendingBits") or 0) > 0:
        return None
    if data.get("isIdleCapReached"):
        return _iso(data.get("idleCapReachedAt")) or now
    cap = _iso(data.get("idleCapReachedAt"))
    return cap if cap is not None and cap - now <= before else None


class Reminders:
    def __init__(self, store, loot, td, wallet, guard, notifier, journal):
        self.store = store
        self.loot = loot
        self.td = td
        self.wallet = wallet
        self.guard = guard
        self.notifier = notifier
        self.journal = journal

    def loop(self):
        while True:
            time.sleep(config.REMINDER_TICK)
            try:
                self.tick()
            except Exception as e:
                print(f"reminders: {e}", flush=True)

    def tick(self, now=None):
        now = now or time.time()
        for u in self.store.users_with_cookie():
            want = ((u.get("prefs") or {}).get("reminders")) or {}
            if not any(want.values()):
                continue
            cookie = u["cookie"]
            if want.get("chests"):
                self._chests(u, cookie, now)
            if want.get("tdCap"):
                self._td_cap(u, cookie, now)
            if want.get("credits"):
                self._credits(u, cookie)

    def _send(self, u, key, title, msg, every=24 * 3600):
        self.journal.log_throttled(("reminder", u["id"]) + tuple(key), f"{title} : {msg}", "info",
                                   every=every, to=audience(uids=[u["id"]]))
        self.notifier.send([u["id"]], ("reminder",) + tuple(key), title, msg, every=every, priority=3)

    # -- coffres
    def _chests(self, u, cookie, now):
        data = self.loot.overview(cookie, max_age=config.REMINDER_REFRESH)
        ov = (data or {}).get("overview") or {}
        if not any(chest_due(ov.get(f"{k}Chest"), now) for k in CHEST_NAMES):
            return
        data = self.loot.overview(cookie, max_age=config.REMINDER_CONFIRM)  # confirmation fraîche
        ov = (data or {}).get("overview") or {}
        if ov.get("isTimedOut"):
            return
        for kind, name in CHEST_NAMES.items():
            due = chest_due(ov.get(f"{kind}Chest"), now)
            if due:
                self._send(u, ("chest", kind, due), name, "disponible — ouvre-le sur le site.")

    # -- Tower Defense
    def _td_cap(self, u, cookie, now):
        before = config.REMINDER_TD_BEFORE
        if td_cap_due(self.td.overview(cookie, max_age=config.REMINDER_REFRESH), now, before) is None:
            return
        data = self.td.overview(cookie, max_age=config.REMINDER_CONFIRM)
        cap = td_cap_due(data, now, before)
        if cap is None:
            return
        left = max(0, round((cap - now) / 60))
        when = "atteint : la production est perdue" if left == 0 else f"dans {left} min"
        self._send(u, ("tdcap", round(cap)), "Tower Defense : plafond de rendement",
                   f"{when}, {data.get('pendingBits')} bits à récupérer sur le site.")

    # -- crédits (aucune lecture : solde projeté)
    def _credits(self, u, cookie):
        missing = self.guard.layer_missing or {}
        todo = {}
        for l in self.store.layers_of(u["id"]):
            if l.get("active") and missing.get(l["id"]):
                todo[l["canvas"]] = todo.get(l["canvas"], 0) + missing[l["id"]]
        for canvas, n in todo.items():
            acc = self.wallet.account(canvas, cookie)
            if not acc or acc.get("unlimited") or (acc.get("credits") or 0) < MAX_CREDITS:
                continue
            self._send(u, ("credits", canvas), f"Crédits au plafond sur « {canvas} »",
                       f"{acc['credits']} crédits et {n} pixel(s) à poser : chaque recharge est perdue "
                       "tant que tu ne poses pas.", every=config.REMINDER_CREDITS_EVERY)
