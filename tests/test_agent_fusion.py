"""Verify that observations may add current labels without modifying older ones."""

from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / x) for x in ("scripts", "tests", "src")]
from test_agent_surface import POSES, scene  # noqa: E402
from rua_surface.outline import detect  # noqa: E402
from verify_rua_fusion import additional  # noqa: E402


if find_spec("mujoco") is not None:
    from rua_fusion.controller import combine, dump


@unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = scene(POSES)
        cls.old = detect(cls.image)

    def test_no_relabelling_and_no_old_item_on_blank_surface(self):
        for image in (self.image, scene([])):
            direct = detect(image)
            current, event = combine(self.old, direct, image)
            self.assertEqual(current, direct)
            counts = additional(dump(self.old), dump(direct), event)
            self.assertEqual(counts, dict(visible=len(direct), channels=0, previous=0))
        tampered = deepcopy(dump(self.old))
        tampered["A"]["color"] = [1, 1, 1]
        with self.assertRaises(AssertionError):
            additional(
                dump(self.old),
                dump(self.old),
                dict(surfaces=tampered, channels={}, previous={}),
            )

    def test_when_old_location_is_reused_current_pixels_are_mandatory(self):
        x, y, w, a, _ = POSES[0]
        image = scene([(x, y, w, a, (227, 234, 239))])
        with patch("rua_shade.extra.vote", return_value=[]):
            proposed, event = combine(self.old, {}, image)
        self.assertEqual(proposed["A"].color, (227, 234, 239))
        self.assertEqual(additional(dump(self.old), {}, event)["previous"], 1)
        for key, value in [("coverage", 0.5), ("original", "Z")]:
            changed = deepcopy(event)
            changed["previous"]["A"][key] = value
            with self.assertRaises(AssertionError):
                additional(dump(self.old), {}, changed)

    def test_channel_votes_must_be_independent_and_measured(self):
        from rua_shade.extra import Vote

        v = self.old["A"]

        def votes(field, unused, name, im, known):
            return [Vote(name, v, 0.9)] if name in ("chroma", "gamma") else []

        with patch("rua_shade.extra.vote", side_effect=votes):
            new, event = combine({}, {}, self.image)
        self.assertEqual(new, {"A": v})
        self.assertEqual(additional({}, {}, event)["channels"], 1)
        bad = deepcopy(event)
        bad["channels"]["A"][1]["source"] = "chroma"
        with self.assertRaises(AssertionError):
            additional({}, {}, bad)
        bad = deepcopy(event)
        bad["channels"]["A"][0]["candidate"]["xy"] = (1.0, 1.0)
        with self.assertRaises(AssertionError):
            additional({}, {}, bad)
