"""Button prohibition can remove authority only. Geometry, goals and order still matter."""

from importlib.util import find_spec
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in ("scripts", "tests", "src", "scripts/rua_stream", "scripts/rua_transfer")
]
from test_agent_compose import setup  # noqa: E402
from rua_button_veto.permission import restriction  # noqa: E402
from rua_button_veto.panel import view  # noqa: E402
from rua_options.menu import fields, convert  # noqa: E402
from rua_requests.AgentRequests.stimuli import CASES  # noqa: E402


class AuthorizationTests(unittest.TestCase):
    def test_unconditional_prohibition(self):
        for words in (
            "Don't tap any buttons.",
            "Use the nearest cup without touching the switch.",
            "NO KEY PRESSES!",
            "Please do not push the button.",
            "Never press anything.",
            "Don’t touch the buttons at all.",
            "只移动杯子。不要按按钮。",
            "请全程都不要触碰按钮。",
            "始终不得操作开关。",
            "禁止按键",
            "搬运红色的罐子，不要按任何按钮。",
        ):
            with self.subTest(words=words):
                self.assertEqual(restriction(words), "mask")

    def test_timing_is_not_a_global_prohibition(self):
        for words in (
            "Do not press the button until the end.",
            "Do not press while the object is moving. Press it afterwards.",
            "中途不要按按钮，结束后按一次。",
            "完成后点击一次。",
            "Press once before moving.",
            "Move the nearest key.",
            "Hold the container.",
        ):
            self.assertEqual(restriction(words), "unchanged", words)
        for words in (
            "Never press the key. Tap it at the end.",
            "禁止按键，最后按一次。",
            "Do not press the red button. Press the blue button.",
            "",
        ):
            self.assertEqual(restriction(words), "decline", words)

    def test_previously_registered_set(self):
        expected = ["mask" if i in {1, 2, 5, 7} else "unchanged" for i in range(10)]
        self.assertEqual(list(map(restriction, CASES)), expected)

    def test_masks_cannot_modify_occupants_or_synthesize_commands(self):
        src = setup()
        self.assertIs(view(src, "Move the piece."), src)
        filtered = view(src, "Never touch the buttons.")
        self.assertEqual(src.state, filtered.state)
        self.assertEqual(set(src.switches), {"J", "K"})
        self.assertFalse(filtered.switches)
        for inverse in (True, False):
            grammar, _ = fields(filtered, "Never touch the buttons.", inverse=inverse)
            self.assertIn('key ::= "-"', grammar)
            for key in ("FJ", "FK", "EJ", "EK"):
                self.assertNotIn(key, grammar)
                with self.assertRaises(ValueError):
                    convert(filtered, "1 " + key, inverse=inverse)
        with self.assertRaises(ValueError):
            view(src, "Never press any button. Press once.")

    @unittest.skipUnless(find_spec("mujoco"), "Use the isolated simulation environment")
    def test_even_a_bypassed_menu_cannot_press(self):
        from rua_dojo.arm import Blocked
        from rua_button_veto.controller import Controller

        controller = Controller.__new__(Controller)
        controller.instruction = "No key presses."
        with self.assertRaises(Blocked):
            next(controller.acknowledge())


if __name__ == "__main__":
    unittest.main()
