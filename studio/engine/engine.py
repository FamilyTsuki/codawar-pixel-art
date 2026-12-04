"""Engine : assemble les composants du moteur et expose l'état pour l'interface.

LECTURE SEULE (règle Codawar) : le moteur lit les canvas, le Tower Defense et les coffres,
calcule et prévient. Il ne pose aucun pixel et n'agit jamais à la place du joueur.
"""

import threading
import time

from .. import config
from ..notify import Notifier
from .board import BoardCache
from .cookies import CookieResolver
from .guard import Guard
from .journal import Journal, audience
from .loot import LootService
from .reminders import Reminders
from .towerdefense import TowerDefense
from .snapshots import Snapshotter
from .stats import StatsTracker
from .wallet import REFILL_INTERVAL, WalletTracker


class Engine:
    def __init__(self, store, client, directory):
        self.store = store
        self.client = client
        settings = lambda: store.settings  # noqa: E731 — lecture à chaud des réglages
        runtime = store.runtime or {}

        self.cookies = CookieResolver(store)
        self.journal = Journal(runtime.get("logs", []))
        self.wallet = WalletTracker()
        self.stats = StatsTracker(runtime.get("stats", {}), runtime.get("heat"))
        self.boards = BoardCache(client, self.cookies.any)
        self.boards.subscribe(lambda canvas, b: self.wallet.observe(canvas, b["account"], b["wallet"], b["t"]))
        self.boards.subscribe(self.stats.observe)
        self.guard = Guard(store, self.boards, self.journal, directory, self.cookies, settings)
        self.snapshotter = Snapshotter(self.boards, store)
        self.loot = LootService(client, store, self.journal)
        self.td = TowerDefense(client, store, self.journal, settings, runtime)
        self.notifier = Notifier(store, self.journal)
        self.reminders = Reminders(store, self.loot, self.td, self.wallet, self.guard,
                                   self.notifier, self.journal)
        self.guard.on_vandal = self._alert_vandal
        client.on_halt = self._alert_halt
        client.on_expired = self._alert_expired

    # -- alertes (le joueur agit lui-même sur le site)
    def _alert_vandal(self, layer, a):
        url = f"https://{config.CODAWAR_HOST}/canvas/{a['canvas']}"
        self.notifier.send(
            self.guard.layer_uids(layer), ("vandal", layer["id"]),
            f"Vandalisme : « {a['layer']} »",
            f"{a['count']} pixels écrasés par {a['who']} sur « {a['canvas']} ». "
            f"{a['missing']} pixel(s) à reposer.\n{url}",
            every=config.ALERT_VANDAL_EVERY, priority=4)

    def _alert_halt(self, reason):
        self.journal.log(f"Lectures Codawar arrêtées : {reason}", "error")
        self.notifier.send(
            [u["id"] for u in self.store.users_with_cookie()], ("halt",),
            "Codawar demande une vérification",
            f"{reason}. L'outil ne lit plus rien tant que ce n'est pas fait.",
            every=3600, priority=5)

    def _alert_expired(self, cookie):
        uids = [u["id"] for u in self.store.users_with_cookie() if u.get("cookie") == cookie]
        self.journal.log_throttled(("expired",), "Cookie Codawar expiré : reconnecte-toi sur le site "
                                   "puis recolle-le dans Réglages", "error", every=3600,
                                   to=audience([cookie], uids))
        self.notifier.send(uids, ("expired",), "Cookie Codawar expiré",
                           "Reconnecte-toi sur le site puis recolle le cookie dans Réglages : "
                           "la surveillance est à l'arrêt.", every=6 * 3600, priority=4)

    # -- tâches de fond
    def start(self):
        _spawn(self.guard.loop)
        _spawn(self._persist_loop)
        _spawn(self._stats_loop)
        _spawn(self.snapshotter.loop)
        _spawn(self.reminders.loop)

    def _persist_loop(self):
        while True:
            time.sleep(config.PERSIST_INTERVAL)
            try:
                self.persist()
            except Exception as e:
                print(f"persist: {e}", flush=True)

    def _stats_loop(self):
        """Relit les canvas suivis pour construire les stats 24/24 (interface fermée ou non)."""
        while True:
            time.sleep(config.STATS_INTERVAL)
            try:
                cookie = self.cookies.any()
                if not cookie:
                    continue
                for canvas in self.boards.canvases() | self.store.watched_canvases():
                    self.boards.fetch(canvas, max_age=config.STATS_INTERVAL - 1, cookie=cookie)
            except Exception as e:
                print(f"stats_loop: {e}", flush=True)

    def persist(self):
        """Sauvegarde l'état d'exécution (stats, carte de chaleur, cerveau TD, journal)."""
        data = {**self.stats.to_runtime(), **self.td.to_runtime(), "logs": self.journal.entries()}
        self.store.save_runtime(data)

    # -- état pour l'interface
    def layer_eta(self, layer_ids=None):
        """Secondes estimées avant d'avoir assez de crédits pour finir chaque calque actif.

        Les calques d'un même compte sur un même canvas partagent ses crédits :
        on additionne leurs pixels manquants. Règle Codawar : 1 crédit / 5 min, max 100.
        """
        missing = self.guard.layer_missing or {}
        groups = {}
        for l in self.store.active_layers():
            if layer_ids is not None and l["id"] not in layer_ids:
                continue
            cookie = self.cookies.for_owner(l.get("owner"))
            if not cookie:
                continue
            groups.setdefault((l["canvas"], cookie), []).append(l["id"])
        out = {}
        for (canvas, cookie), ids in groups.items():
            rem = sum(missing.get(i, 0) for i in ids)
            if not rem:
                continue
            acc = self.wallet.account(canvas, cookie)
            if not acc:
                continue
            credits = max(0, acc["credits"] or 0)
            if acc["unlimited"] or rem <= credits:
                eta = 0
            else:
                first = acc["nextIn"] if acc["nextIn"] is not None else REFILL_INTERVAL
                eta = max(0.0, first) + (rem - credits - 1) * REFILL_INTERVAL
            for i in ids:
                out[i] = round(eta)
        return out

    def status(self, canvas, user):
        """État vu par UN compte : son solde, son journal, ses calques.

        Rien d'un autre compte n'y figure (sauf les calques des projets dont il est membre).
        """
        cookie = user.get("cookie") or ""
        cookies = {cookie} if cookie else set()
        mine = {l["id"] for l in self.store.layers_of(user["id"])}
        missing = self.guard.layer_missing or {}
        alert = self.guard.vandal_alert
        return {
            "readOnly": True,
            "halted": self.client.halted,
            "closed": self.boards.is_closed(canvas),
            **self.wallet.snapshot(canvas, cookies),
            "layerEta": self.layer_eta(mine),
            "logs": self.journal.entries(audience(cookies, [user["id"]])),
            "layerMissing": {lid: n for lid, n in missing.items() if lid in mine},
            "vandalAlert": alert if alert and alert.get("layerId") in mine else None,
            "nextGuard": self.guard.next_run_in(),
        }


def _spawn(target, *args):
    threading.Thread(target=target, args=args, daemon=True).start()
