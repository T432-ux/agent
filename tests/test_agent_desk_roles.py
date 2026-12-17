"""Physical re-binding of a two-argument operation from two visual choices."""

from importlib.util import find_spec
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


@unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
class ReadingTests(unittest.TestCase):
    def setUp(self):
        import run_rua_roles as roles
        from catalog import Scene, Feature

        self.api = roles
        items = {
            k: Feature(form, (i * 0.07, 0.02), 0.06, 0.0, 0.06, 0.04, 0.0)
            for i, (k, form) in enumerate(
                zip("ABCDE", ("rim", "rim", "pinch", "plane", "pull"))
            )
        }
        self.scene = Scene(0.0, 10, items)
        self.now = Scene(0.0, 20, dict(items))

    def test_stop_and_physical_correction_are_separate(self):
        from rua_roles.bindings import revise, decision

        code, roles = revise("GAB", "BA", self.scene, self.now)
        self.assertEqual(code, "GBA")
        self.assertEqual(roles, {"A": "A", "B": "B"})
        self.assertEqual(decision("direct", "GAB", code), "GAB")
        self.assertIsNone(decision("gate", "GAB", code))
        self.assertEqual(decision("repair", "GAB", code), "GBA")
        self.assertIsNone(decision("repair", "GAB", None))
        self.assertEqual(decision("gate", "GAB", "GAB"), "GAB")

    def test_shared_references_and_extra_buttons(self):
        from rua_roles.bindings import revise
        from servo import Refusal

        self.assertEqual(
            revise("OE.IAE.CE", "CE", self.scene, self.now)[0], "OE.ICE.CE"
        )
        for code, pair in [
            ("GAB", "X"),
            ("GAB", "AC"),
            ("GAB", "AA"),
            ("GAB", "FA"),
            ("ICB.CE", "AE"),
            ("IAE.CE", "AB"),
            ("GAB.GCA", "CA"),
        ]:
            with self.assertRaises(Refusal):
                revise(code, pair, self.scene, self.now)

    def test_preflight_refuses_changed_geometry(self):
        from rua_roles.bindings import revise
        from servo import Refusal
        from dataclasses import replace

        self.now.items["Q"] = self.now.items["A"]
        with self.assertRaises(Refusal):
            revise("GAB", "AB", self.scene, self.now)
        self.now.items.pop("A")
        self.assertEqual(revise("GAB", "AB", self.scene, self.now)[1]["A"], "Q")
        self.now.items["Q"] = replace(self.now.items["Q"], xy=(0.011, 0.02))
        with self.assertRaises(Refusal):
            revise("GAB", "AB", self.scene, self.now)

    def test_held_denominator(self):
        from collections import Counter

        rows = self.api.schedule("held")
        self.assertEqual(len(rows), 90)
        self.assertEqual({i["index"] for i in rows}, set(range(90)))
        self.assertEqual({i["state"] for i in rows}, {43})
        self.assertEqual(set(Counter(tuple(r["order"]) for r in rows).values()), {15})
