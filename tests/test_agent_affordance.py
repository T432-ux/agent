"""Exercise perception, re-binding and result accounting for measured contact programs."""

from dataclasses import replace
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in (
        "src",
        "scripts",
        "scripts/rua_affordance",
        "scripts/rua_compact",
        "scripts/rua_rim",
        "scripts/rua_transfer",
        "scripts/rua_stream",
    )
]

from catalog import Scene, Feature, bind  # noqa: E402
from commands import parse  # noqa: E402
from perform import verify_contact  # noqa: E402
from placement import escape, pocket  # noqa: E402
from rails import measure_pulls  # noqa: E402
from servo import Refusal  # noqa: E402
from verify_rua_affordance import check_claim, order, score  # noqa: E402


def pull(y):
    return Feature("pull", (0.01, y), 1.09, 1.09, 0.085, 0.015, 0.0, (0, 1))


def panel(direction):
    x, z = np.meshgrid(np.linspace(-0.12, 0.12, 330), np.linspace(0.91, 1.10, 420))
    y = np.full_like(x, -0.204)
    body = np.stack((x, direction * y, z), axis=-1)
    for lo in (0.96, 1.043):
        mask = (abs(x) < 0.042) & (abs(z - lo) < 0.0075)
        body[..., 1][mask] += direction * (
            0.024 + np.sqrt(0.0075**2 - (z[mask] - lo) ** 2)
        )
    return body


class TestAffordance(unittest.TestCase):
    def test_face_and_extrusion(self):
        for sign in (-1, 1):
            cloud = panel(sign)
            pulls = measure_pulls(cloud, 0.90)
            self.assertEqual(len(pulls), 2)
            for p, z in zip(pulls, (1.043, 0.96), strict=True):
                self.assertEqual(p.normal, (0, sign))
                np.testing.assert_allclose(p.xyz, [0.0, -0.18 * sign, z], atol=0.0015)
            cloud[..., 1] = -0.204 * sign
            self.assertEqual(measure_pulls(cloud, 0.90), [])

    def test_typed_command_boundary(self):
        items = {"A", "B", "C"}
        self.assertFalse(parse("X", items))
        self.assertEqual(parse("OA.IBA.CA", items), ("OA", "IBA", "CA"))
        for bad in (
            "OA.IBB",
            "OA.GBZ",
            "OA.IBAC",
            None,
            "",
            "oa",
            "X.CA",
            "TA.TA.TA.TA",
            "OB\n",
            "GBB",
            "call()",
        ):
            with self.subTest(text=bad), self.assertRaises(Refusal):
                parse(bad, items)

    def test_changed_letters_and_direction(self):
        old = pull(-0.210)
        moved = pull(-0.057)
        scene = Scene(0.90, 220, dict(B=moved, A=pull(-0.32)))
        with self.assertRaises(Refusal):
            bind(scene, old)
        now, proof = verify_contact("O", scene, old, None)
        self.assertTrue(proof["confirmed"])
        self.assertEqual(proof["ref"], "B")
        self.assertAlmostEqual(proof["slide"], 0.153)
        self.assertEqual(now, moved)
        for rival in (
            replace(moved, xy=(0.04, -0.06)),
            replace(moved, normal=(0, -1)),
            pull(-0.19),
        ):
            with self.assertRaises(Refusal):
                verify_contact("O", Scene(0.90, 220, dict(B=rival)), old, None)
        with self.assertRaises(Refusal):
            verify_contact(
                "O", Scene(0.90, 220, dict(A=moved, B=pull(-0.054))), old, None
            )

    def test_current_floor_and_overhang(self):
        bar = pull(-0.055)
        floor = Feature("plane", (-0.01, -0.144), 1.06, 1.06, 0.15, 0.125, 0.0)
        source = Feature("rim", (0.01, -0.02), 0.95, 0.906, 0.11, 0.11, 0.0)
        scene = Scene(0.90, 48, dict(A=bar, B=source, C=floor))
        self.assertAlmostEqual(pocket(scene, bar).level, floor.top)
        np.testing.assert_allclose(escape(scene, source), [0.0, 0.050], atol=1e-6)
        obstacle = replace(source, xy=(0.01, 0.06))
        with self.assertRaises(Refusal):
            escape(Scene(0.90, 48, {**scene.items, "D": obstacle}), source)
        with self.assertRaises(Refusal):
            pocket(Scene(0.90, 48, dict(A=bar)), bar)
        with self.assertRaises(Refusal):
            pocket(Scene(0.90, 48, {**scene.items, "D": floor}), bar)

    def test_grid_and_no_leakage(self):
        self.assertFalse(set(order("dev")) & set(order("transfer")))
        for group, n in (("goals", 500), ("mixed", 350)):
            rows = [t for i in range(0, 50, 5) for t in order(f"{group}-{i:02d}")]
            self.assertEqual(len(rows), n)
            self.assertEqual(len(set(rows)), n)
            if group == "mixed":
                self.assertFalse({0, 1, 7} & {i for _, i, _ in rows})
        for invalid in ("mixed-01", "goals-50", "transfer-00"):
            with self.assertRaises(AssertionError):
                order(invalid)

    def test_partial_program_and_empty_episode(self):
        with self.assertRaises(AssertionError):
            check_claim(["OB", "IAB"], [])
        t = dict(language="Move a bowl", suite="test", index=1, state=0)
        p = dict(
            instruction=t["language"],
            requests=[],
            holds=[],
            segments=[],
            status="Refusal",
            reason="missing",
            begin=1,
            end=3,
            dispatched=None,
        )
        tr = dict(
            controls=[
                dict(
                    step=i, phase="settle", action=[0.0] * 6 + [-1.0], proprio=[0.0] * 8
                )
                for i in range(1, 11)
            ],
            frames=[
                dict(
                    name="frame-00.npz", step=10, reason="initial", fingerprint="a" * 64
                )
            ],
        )
        j = dict(
            identity=t,
            native_trace=[dict(step=i, native=i == 4, poses={}) for i in range(11)],
        )
        summary = score(t, (p, tr, j), ["bowl"])
        self.assertTrue(summary["ever"])
        self.assertFalse(summary["native"] or summary["complete"])
        for change in (
            dict(status="verified"),
            dict(dispatched=1),
            dict(holds=[[1, 2]]),
        ):
            with self.assertRaises(AssertionError):
                score(t, ({**p, **change}, tr, j), ["bowl"])
