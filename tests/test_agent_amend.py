"""An interruption cannot relabel a held item or silently resume the old plan."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_relative.plan import parse  # noqa: E402
from rua_amend.tool import apply, amend, require_change, request  # noqa: E402


class AmendmentTests(unittest.TestCase):
    def setUp(self):
        self.before = parse("AAR12CAL17BCD08", "ABC")

    def test_only_the_active_motion_can_change(self):
        code = amend(self.before, 1, True, "above 14")
        self.assertEqual(code, "AAR12CAU14BCD08")
        require_change(self.before, 1, code, "ABC")
        for text in (
            "AAR12CAL17BCD08",
            "AAR12CAU14",
            "AAR12CAU14ACD08",
            "AAL12CAU14BCD08",
            "AAR12BAU14BCD08",
            "AAR12CBU14BCD08",
        ):
            with self.subTest(action=text), self.assertRaises(ValueError):
                require_change(self.before, 1, text, "ABC")

    def test_no_dispatch_without_positive_complete_acknowledgement(self):
        for word in (
            "WAIT",
            "",
            None,
            "above",
            "above 35",
            "above 12\nSTOP",
            "right 12 extra",
        ):
            with self.subTest(answer=word), self.assertRaises(ValueError):
                amend(self.before, 1, True, word)
        for index, holding in [(0, True), (1, False), (3, True), (-1, True)]:
            with self.assertRaises(ValueError):
                amend(self.before, index, holding, "left 14")
        self.assertEqual(amend(self.before, 1, True, "STOP"), "X")

    def test_repeated_or_stale_instructions_do_not_resume(self):
        arm = SimpleNamespace(
            epoch=2,
            state="waiting",
            done=False,
            program=self.before,
            progress=1,
            holding=True,
            original="ABC",
            accept=Mock(),
            stop=Mock(),
        )
        self.assertEqual(apply(arm, 8, 1, "above 14"), "")
        arm.accept.assert_called_once_with(8, 1, "")
        arm.stop.assert_not_called()
        arm.accept.reset_mock()
        self.assertEqual(apply(arm, 9, 2, "left 17"), "")
        arm.accept.assert_not_called()
        arm.stop.assert_called_once()
        self.assertIn("unchanged", str(arm.stop.call_args.args[0]))

    def test_edit_contains_only_the_latest_user_message(self):
        p = request("Wait", "loc")
        self.assertEqual(p["messages"][1], dict(role="user", content="Wait"))
        self.assertNotIn("image_url", str(p))
        self.assertNotIn("AAR12", str(p))
        self.assertEqual(len(p["messages"]), 2)
