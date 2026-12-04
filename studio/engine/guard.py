"""Surveillance des calques actifs : relit le canvas, compte les pixels faux et détecte
le vandalisme. LECTURE SEULE : rien n'est posé, le joueur répare lui-même sur le site."""

import collections
import threading
import time

from .. import config
from .board import ME, in_board
from .journal import audience


def border_depths(coords):
    """Distance de chaque pixel au contour extérieur du dessin (0 = bordure/contour)."""
    shape = set(coords)
    depth = {}
    q = collections.deque()
    for c, r in shape:
        if ((c - 1, r) not in shape or (c + 1, r) not in shape
                or (c, r - 1) not in shape or (c, r + 1) not in shape):
            depth[(c, r)] = 0
            q.append((c, r))
    while q:
        c, r = q.popleft()
        d = depth[(c, r)] + 1
        for nc, nr in ((c - 1, r), (c + 1, r), (c, r - 1), (c, r + 1)):
            if (nc, nr) in shape and (nc, nr) not in depth:
                depth[(nc, nr)] = d
                q.append((nc, nr))
    return depth


def build_target(layers, board):
    """Pixels voulus par les calques : ({(c, r): hex}, {(c, r): id du calque}).

    Ordre des calques : le dernier est au-dessus.
    """
    target, owner_of = {}, {}
    for l in layers:
        for dx, dy, h in l["pixels"]:
            c, r = l["x"] + dx, l["y"] + dy
            if in_board(board, c, r):
                target[(c, r)] = h.lower()
                owner_of[(c, r)] = l["id"]
    return target, owner_of


class Guard:
    def __init__(self, store, boards, journal, directory, cookies, settings):
        self.store = store
        self.boards = boards
        self.journal = journal
        self.directory = directory  # pseudos de nos comptes
        self.cookies = cookies      # CookieResolver
        self.settings = settings    # callable -> dict des réglages
        self._lock = threading.Lock()
        self._kick = threading.Event()
        self.last_run = 0
        self.layer_missing = {}     # id calque -> pixels encore faux
        self._prev_attacked = {}    # id calque -> cases écrasées au tour précédent
        self.vandal_alert = None
        self.on_vandal = None       # fn(layer, alert) : prévenir le joueur (ntfy, Discord…)

    # -- déclenchement
    def kick(self):
        """Relecture immédiate."""
        self._kick.set()

    def _interval(self):
        return max(config.MIN_READ_INTERVAL, float(self.settings().get("guardInterval", 60)))

    def next_run_in(self):
        return max(0, round(self.last_run + self._interval() - time.time()))

    def loop(self):
        while True:
            kicked = self._kick.wait(timeout=1)
            self._kick.clear()
            if kicked or time.time() - self.last_run >= self._interval():
                self.last_run = time.time()
                try:
                    self.run()
                except Exception as e:
                    self.journal.log(f"Erreur surveillance : {e}", "error")

    # -- un tour de surveillance
    def run(self):
        by_canvas = collections.defaultdict(list)
        for l in self.store.active_layers():
            by_canvas[l["canvas"]].append(l)
        missing = {}
        for canvas, layers in by_canvas.items():
            missing.update(self._guard_canvas(canvas, layers))
        with self._lock:
            self.layer_missing = missing

    def layer_uids(self, layer):
        """Comptes concernés par un calque : son auteur et les membres de son projet."""
        uids = {layer.get("owner")}
        project = self.store.find_project(layer.get("project")) if layer.get("project") else None
        if project:
            uids |= set(project.get("members", []))
        return {u for u in uids if u}

    def layer_audience(self, layer):
        """Public du journal pour un calque."""
        return audience(uids=self.layer_uids(layer))

    def _guard_canvas(self, canvas, layers):
        # n'importe quel cookie valide suffit pour lire le canvas
        reader = next((cks[0] for cks in (self.cookies.for_layer(l) for l in layers) if cks), None) \
            or self.cookies.any()
        board = self.boards.fetch(canvas, cookie=reader) if reader else None
        if board is None:
            self.journal.log(f"Lecture du canvas '{canvas}' impossible", "error",
                             to=tuple(t for l in layers for t in self.layer_audience(l)))
            return {}
        now = time.time()
        pixels = board["pixels"]
        target, owner_of = build_target(layers, board)
        # case vide ≠ blanc : un pixel blanc voulu sur une case vide doit être posé
        todo = [(c, r, h) for (c, r), h in target.items() if pixels.get((c, r), [None])[0] != h]

        missing = {l["id"]: 0 for l in layers}
        for c, r, _ in todo:
            missing[owner_of[(c, r)]] += 1

        # un pixel "attaqué" = une de NOS cases maintenant peinte par un AUTRE joueur (pas vide, pas nous)
        ours = self.directory.our_names() | {"", ME}

        def attacked(c, r):
            o = pixels.get((c, r))
            return bool(o) and o[1] not in ours

        self._detect_vandalism(canvas, layers, pixels, target, owner_of, attacked, now, missing)
        return missing

    def _detect_vandalism(self, canvas, layers, pixels, target, owner_of, attacked, now, missing):
        """Alerte basée sur de VRAIES attaques (pas sur des pixels jamais posés)."""
        atk = collections.Counter()                          # calque -> cases écrasées par d'autres
        atk_who = collections.defaultdict(collections.Counter)  # calque -> {joueur: n}
        for (c, r), lid in owner_of.items():
            if attacked(c, r) and pixels[(c, r)][0] != target[(c, r)]:
                atk[lid] += 1
                atk_who[lid][pixels[(c, r)][1]] += 1
        threshold = int(self.settings().get("vandalThreshold", 12))
        for l in layers:
            prev = self._prev_attacked.get(l["id"], 0)
            jump = atk[l["id"]] - prev
            if prev <= 2 and jump >= threshold:
                who = ", ".join(f"{n} ({k})" for n, k in atk_who[l["id"]].most_common(3)) or "inconnu"
                self.journal.log(f"VANDALISME sur « {l['name']} » : {jump} pixels écrasés. Auteur(s) : {who}", "error",
                                 to=self.layer_audience(l))
                alert = {"layerId": l["id"], "layer": l["name"], "canvas": canvas,
                         "count": jump, "who": who, "t": now, "missing": missing.get(l["id"], 0)}
                with self._lock:
                    self.vandal_alert = alert
                if self.on_vandal:
                    try:
                        self.on_vandal(l, alert)
                    except Exception as e:
                        print(f"on_vandal: {e}", flush=True)
            self._prev_attacked[l["id"]] = atk[l["id"]]
