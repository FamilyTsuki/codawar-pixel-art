"""Rappels : prévus sur la dernière lecture, confirmés par une relecture, jamais d'action."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from studio.engine import reminders as rm  # noqa: E402


class Due(unittest.TestCase):
    def test_chest_due(self):
        now = 1_800_000_000
        self.assertEqual(rm.chest_due({"isAvailable": True, "availableAt": "x"}, now), "x")
        self.assertIsNone(rm.chest_due({"availableAt": "2099-01-01T00:00:00Z"}, now))
        self.assertEqual(rm.chest_due({"availableAt": "2020-01-01T00:00:00Z"}, now), "2020-01-01T00:00:00Z")
        self.assertIsNone(rm.chest_due({"isAvailable": True, "remainingToday": 0}, now))
        self.assertIsNone(rm.chest_due(None, now))

    def test_td_cap_due(self):
        now = 1_800_000_000
        soon = {"pendingBits": 5, "idleCapReachedAt": "2027-01-15T08:20:00Z"}
        t = rm._iso(soon["idleCapReachedAt"])
        self.assertEqual(rm.td_cap_due(soon, t - 600, 1800), t)
        self.assertIsNone(rm.td_cap_due(soon, t - 3600, 1800))
        self.assertIsNone(rm.td_cap_due({**soon, "pendingBits": 0}, t, 1800))
        self.assertIsNone(rm.td_cap_due(None, now, 1800))


class Tick(unittest.TestCase):
    def setUp(self):
        self.sent, self.reads = [], []
        test = self

        class Loot:
            def overview(self, cookie, max_age):
                test.reads.append(("loot", max_age))
                return {"overview": {"dailyChest": {"isAvailable": True, "availableAt": "d1"},
                                     "hourlyChest": {"availableAt": "2099-01-01T00:00:00Z"}}}

        class TD:
            def overview(self, cookie, max_age):
                test.reads.append(("td", max_age))
                return {"pendingBits": 0}

        class Wallet:
            def account(self, canvas, cookie):
                return {"credits": 100, "unlimited": False}

        class Guard:
            layer_missing = {"L1": 7}

        class Store:
            users = None

            def users_with_cookie(self):
                return [{"id": "u1", "cookie": "c", "prefs": {"reminders": {"chests": True, "credits": True,
                                                                             "tdCap": True}}},
                        {"id": "u2", "cookie": "c2", "prefs": {}}]

            def layers_of(self, uid):
                return [{"id": "L1", "canvas": "cv", "active": True}]

        class Notifier:
            def send(self, uids, key, title, msg, **kw):
                test.sent.append((uids, key[1:]))

        class Journal:
            def log_throttled(self, *a, **k):
                return True

        self.r = rm.Reminders(Store(), Loot(), TD(), Wallet(), Guard(), Notifier(), Journal())

    def test_tick_sends_due_reminders_only_for_opted_in_users(self):
        self.r.tick(now=1_800_000_000)
        self.assertEqual(sorted(k for _, k in self.sent), [("chest", "daily", "d1"), ("credits", "cv")])
        self.assertTrue(all(u == ["u1"] for u, _ in self.sent))
        # coffre : lecture de fond puis confirmation fraîche ; TD : pas de bits en attente, pas de confirmation
        self.assertEqual(self.reads, [("loot", rm.config.REMINDER_REFRESH), ("loot", rm.config.REMINDER_CONFIRM),
                                      ("td", rm.config.REMINDER_REFRESH)])


if __name__ == "__main__":
    unittest.main()
