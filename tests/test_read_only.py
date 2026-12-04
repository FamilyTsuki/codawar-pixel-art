"""Garde-fous v2 : l'outil ne doit jamais agir sur Codawar (règle anti-bot).

Lancer : python -m unittest discover -s tests
"""

import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import config  # noqa: E402
from studio.codawar import CodawarClient, ReadOnlyViolation  # noqa: E402
from studio.engine.board import BoardCache  # noqa: E402


class ClientIsGetOnly(unittest.TestCase):
    def test_non_get_methods_are_refused_before_the_network(self):
        client = CodawarClient(host="invalid.invalid")
        for method in ("POST", "PUT", "PATCH", "DELETE", "post"):
            with self.assertRaises(ReadOnlyViolation):
                client.request(method, "/canvases/x/pixels", "codawar_session=x")

    def test_client_has_no_post_helper(self):
        self.assertFalse(hasattr(CodawarClient, "post"))

    def test_halted_client_sends_nothing(self):
        client = CodawarClient(host="invalid.invalid")
        client.halt("vérification")
        res = client.get("/me", "codawar_session=x")
        self.assertEqual(res["code"], "HUMAN_CHECK")


class SourceHasNoActions(unittest.TestCase):
    """Aucun chemin d'action Codawar ne doit réapparaître dans le code."""

    FORBIDDEN = [
        r"\.post\(",                      # appel POST via le client
        r"x-codawar-request",             # en-tête anti-CSRF des actions du site
        r"/pixels\b",                     # pose de pixel
        r"chest-claims",                  # coffres
        r"/openings|batch-openings",      # lootboxes
        r"/tools\b",                      # outils de destruction
        r"tower-defense/(waves|towers|slots|yield-collections)",  # actions TD
    ]

    def test_python_sources(self):
        hits = []
        for path in (ROOT / "studio").rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for pat in self.FORBIDDEN:
                for m in re.finditer(pat, text):
                    line = text.count("\n", 0, m.start()) + 1
                    hits.append(f"{path.relative_to(ROOT)}:{line} {pat}")
        self.assertEqual(hits, [])


class ReadsAreThrottled(unittest.TestCase):
    def test_one_read_per_canvas_per_interval(self):
        calls = []

        class FakeClient:
            def canvas(self, cookie, canvas, timeout=30):
                calls.append(canvas)
                return {"status": "success", "value": {
                    "pixels": {"cells": [], "owners": []}, "zones": [{"zoneColumn": 0, "zoneRow": 0}]}}

        boards = BoardCache(FakeClient(), lambda: "codawar_session=x")
        for _ in range(5):
            boards.fetch("c1", max_age=0)  # même max_age=0 ne force pas de relecture
        boards.fetch("c2", max_age=0)
        self.assertEqual(calls, ["c1", "c2"])
        self.assertGreaterEqual(config.MIN_READ_INTERVAL, 60)



class AlertTargets(unittest.TestCase):
    """Les alertes partent vers le joueur, jamais vers Codawar ni le réseau interne."""

    def test_valid_targets(self):
        from studio.notify import clean_target
        self.assertEqual(clean_target("ntfy", "mon-sujet-secret"), "https://ntfy.sh/mon-sujet-secret")
        self.assertEqual(clean_target("ntfy", "https://ntfy.example.org/abc"), "https://ntfy.example.org/abc")
        self.assertEqual(clean_target("discord", "https://discord.com/api/webhooks/1/x"),
                         "https://discord.com/api/webhooks/1/x")
        self.assertEqual(clean_target("ntfy", "  "), "")

    def test_refused_targets(self):
        from studio.notify import NotifyError, clean_target
        bad = [
            ("ntfy", "https://codawar.coda.school/x"),
            ("ntfy", "http://ntfy.sh/x"),
            ("ntfy", "https://ntfy.sh/"),
            ("ntfy", "https://user:pw@ntfy.sh/x"),
            ("ntfy", "https://ntfy.sh:8443/x"),
            ("discord", "https://evil.example/api/webhooks/1/x"),
            ("discord", "https://discord.com/other"),
        ]
        for kind, url in bad:
            with self.assertRaises(NotifyError, msg=url):
                clean_target(kind, url)

    def test_private_hosts_are_not_called(self):
        from studio.notify import _public_host
        for host in ("127.0.0.1", "10.0.0.5", "192.168.1.10", "::1", "169.254.169.254"):
            self.assertFalse(_public_host(host), host)

    def test_notifier_throttles_per_user_and_key(self):
        from studio.notify import Notifier
        sent = []

        class Store:
            users = {"u1": {"prefs": {"notify": {"ntfy": "https://ntfy.sh/t"}}}, "u2": {"prefs": {}}}

        n = Notifier(Store(), journal=None)
        n._send_all = lambda uid, targets, *a: sent.append(uid)
        import threading
        real = threading.Thread
        threading.Thread = lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})()
        try:
            n.send(["u1", "u2"], "k", "t", "m")
            n.send(["u1"], "k", "t", "m")      # même clé : ignorée
            n.send(["u1"], "k2", "t", "m")     # autre clé : envoyée
        finally:
            threading.Thread = real
        self.assertEqual(sent, ["u1", "u1"])


if __name__ == "__main__":
    unittest.main()
