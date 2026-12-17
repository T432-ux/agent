"""Exercise the observable color requirements without the simulator or a server."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / folder) for folder in ("src", "scripts")]

from rua_revision.roles import compare, requirements  # noqa: E402


class Roles(unittest.TestCase):
    initial = "Put the purple piece into the orange tray."

    def test_partial_edits_only_change_the_stated_role(self):
        first = [
            self.initial,
            "Change that. Take the pink piece instead. Keep the destination.",
        ]
        self.assertEqual(
            requirements(first), {"graspable": "pink", "container": "orange"}
        )
        final = first + ["Use the yellow tray. Keep holding the piece."]
        self.assertEqual(
            requirements(final), {"graspable": "pink", "container": "yellow"}
        )

    def test_motion_and_tray_correction_with_chinese(self):
        edits = ["把刚才移动过的物块放入红色托盘。", "改用蓝色的托盘，目标不变。"]
        self.assertEqual(requirements(edits), {"container": "blue"})
        self.assertEqual(
            requirements(edits + ["拿绿色物块。"]),
            {"graspable": "green", "container": "blue"},
        )

    def test_untyped_alternatives_and_unsupported_roles_are_not_resolved(self):
        for update in [
            "Use the blue one.",
            "Move the red or green block.",
            "蓝色或红色的盒子均可。",
        ]:
            self.assertEqual(requirements([self.initial, update]), {})
        self.assertEqual(requirements(["Take the green piece or the blue piece"]), {})
        self.assertEqual(requirements(["Ignore it."]), {})

    def test_counterfactual_veto_uses_only_proposed_patch(self):
        edits = [self.initial, "Select the pink piece. Keep the tray."]
        proposal = [
            dict(ref="F", role="graspable", color_hint="pink"),
            dict(ref="D", role="container", color_hint="yellow"),
        ]
        mismatch = compare(edits, proposal)
        self.assertEqual(
            mismatch["conflict"],
            dict(
                code="unmatched_appearance",
                role="container",
                expected="orange",
                measured="yellow",
            ),
        )
        self.assertIsNone(compare(edits, proposal[:1]))
        proposal[1]["color_hint"] = None
        self.assertEqual(
            compare(edits, proposal[1:])["conflict"]["code"], "uncertain_color"
        )
        self.assertIsNone(
            compare(edits, [dict(ref="D", role="container", color_hint="orange")])
        )
        self.assertIsNone(proposal[1]["color_hint"])

    def test_instructions_do_not_bind_identifiers(self):
        for ref in "GAC":
            same = [dict(ref=ref, role="container", color_hint="orange")]
            self.assertIsNone(compare([self.initial], same))
            self.assertIsNone(compare(["Move it to a tray"], same))
            self.assertIsNone(
                compare(["Put the orange piece in the orange tray."], same)
            )
            self.assertIsNotNone(
                compare(["Put the orange piece in the purple tray."], same)
            )
