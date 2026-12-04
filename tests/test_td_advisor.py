"""Conseiller Tower Defense (lecture seule) : fusion, réorganisation, vente, apprentissage."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from studio.engine import towerdefense as td  # noqa: E402


def tower(tid, type_id="gun", slot=None, level=1, stars=0, dps=10, rng=3.0, rarity="common", **kw):
    return {"id": tid, "type": {"id": type_id, "name": type_id.capitalize()}, "slot": slot, "level": level,
            "stars": stars, "damagePerSecond": dps, "rangeTiles": rng, "rarity": rarity, **kw}


class Geometry(unittest.TestCase):
    def test_range_everywhere_covers_the_whole_path(self):
        self.assertAlmostEqual(td.coverage(1, None), td.PATH_LENGTH)
        self.assertGreater(td.coverage(1, None), td.coverage(1, 3.0))
        self.assertEqual(td.coverage(None, None), 0.0)


class Fusion(unittest.TestCase):
    def test_three_copies_same_type_and_note(self):
        ts = [tower("a", slot=1, level=5), tower("b", level=2), tower("c", level=1), tower("d", stars=1)]
        (parts, kept, stars), = td.fusion_groups(ts)
        self.assertEqual(kept["id"], "a")          # la posée la plus haut niveau est gardée
        self.assertEqual({t["id"] for t in parts}, {"a", "b", "c"})
        self.assertEqual(stars, 1)

    def test_two_copies_for_legendary_and_none_for_limited(self):
        self.assertEqual(len(td.fusion_groups([tower("a", rarity="legendary"), tower("b", rarity="legendary")])), 1)
        self.assertEqual(td.fusion_groups([tower(x, rarity="limited") for x in "abc"]), [])
        self.assertEqual(td.fusion_groups([tower(x, stars=5) for x in "abc"]), [])

    def test_fusion_option_uses_next_stars_dps_and_price(self):
        brain = td.Brain()
        ts = [tower("a", slot=1, level=5, nextStars={"damagePerSecond": 30}), tower("b"), tower("c")]
        data = {"towers": ts, "ownedSlots": [1], "bitBalance": 1000}
        fusion = next(o for o in td.advise(data, brain, 45, 0)["buy"] if o["kind"] == "fusion")
        self.assertEqual(fusion["cost"], td.FUSION_PRICES[1])
        self.assertGreater(fusion["jalons"], 0)


class Layout(unittest.TestCase):
    def test_suggests_moving_a_strong_reserve_tower_in(self):
        ts = [tower("weak", slot=1, dps=1), tower("strong", dps=100, type_id="laser")]
        adv = td.advise({"towers": ts, "ownedSlots": [1]}, td.Brain(), 45, 0)
        self.assertIsNotNone(adv["layout"])
        self.assertEqual(adv["layout"]["moves"][0]["tower"], "Laser")
        self.assertEqual(adv["sell"], [])  # « weak » n'a pas de recycleValue : rien à vendre

    def test_no_slot_purchase_while_an_owned_slot_is_free(self):
        ts = [tower("a", slot=1, dps=50), tower("b", dps=40, type_id="laser")]
        data = {"towers": ts, "ownedSlots": [1, 2], "maximumSlots": 10, "nextSlotCost": 300}
        adv = td.advise(data, td.Brain(), 45, 0)
        self.assertFalse([o for o in adv["buy"] if o["kind"] == "slot"])
        moved = {m["tower"]: m for m in adv["layout"]["moves"]}
        self.assertIn("Laser", moved)                 # la réserve entre dans un slot possédé
        self.assertIsNone(moved["Laser"]["from"])

    def test_placement_lists_every_owned_slot_with_an_action(self):
        ts = [tower("weak", slot=1, dps=1), tower("strong", dps=100, type_id="laser")]
        rows = td.advise({"towers": ts, "ownedSlots": [1, 2]}, td.Brain(), 45, 0)["placement"]
        self.assertEqual([r["slot"] for r in rows], [1, 2])
        acts = {r["target"]["name"]: r["action"] for r in rows if r["target"]}
        self.assertEqual(acts["Laser"], "place")
        self.assertEqual({r["action"] for r in rows} - {"place", "move", "keep"}, set())

    def test_placement_keeps_everything_when_gain_is_tiny(self):
        ts = [tower("a", slot=1, dps=100)]
        rows = td.advise({"towers": ts, "ownedSlots": [1, 2]}, td.Brain(), 45, 0)["placement"]
        self.assertEqual([r["action"] for r in rows], ["keep", "empty"])

    def test_no_layout_when_already_best(self):
        ts = [tower("a", slot=1, dps=100)]
        self.assertIsNone(td.advise({"towers": ts, "ownedSlots": [1]}, td.Brain(), 45, 0)["layout"])


class Sell(unittest.TestCase):
    def test_sells_useless_reserve_but_not_starter_permanent_or_fusion(self):
        ts = [tower("placed", slot=1, dps=100, type_id="laser"),
              tower("junk", type_id="old", recycleValue=40),
              tower("starter", type_id="base", recycleValue=10, isStarter=True),
              tower("perm", type_id="rare", recycleValue=90, isPermanent=True),
              *[tower(f"f{i}", type_id="trio", recycleValue=5) for i in range(3)]]
        sell = td.advise({"towers": ts, "ownedSlots": [1]}, td.Brain(), 45, 0)["sell"]
        self.assertEqual([s["towerId"] for s in sell], ["junk"])


class Learning(unittest.TestCase):
    def test_record_increase_is_a_won_wave(self):
        b = td.Brain()
        b.seen(100, 10)
        b.seen(100, 10)            # pas de changement
        b.seen(150, 12)            # record battu
        self.assertEqual([(w, won) for _, w, won in b.obs], [(10, True), (12, True)])
        self.assertEqual(b.history[-1]["wave"], 12)
        self.assertEqual(td.Brain(b.to_raw()).last_record, 12)


if __name__ == "__main__":
    unittest.main()
