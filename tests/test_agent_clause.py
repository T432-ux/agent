"""Pairs differ in wording after the same action, never in scene or schedule."""

from dataclasses import asdict, replace
from importlib.util import find_spec
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in ("scripts", "scripts/rua_stream", "scripts/rua_transfer", "src")
]


@unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
class TestScope(unittest.TestCase):
    def test_controlled_interventions_match_exactly(self):
        from rua_compass.cases import generate
        from replay_rua_clause import cross

        for example in generate("transfer"):
            if example.condition != "slide":
                with self.assertRaises(ValueError):
                    cross(example)
                continue
            arms = cross(example)
            self.assertEqual(len({item.scenario.edit for item in arms.values()}), 4)
            for item in arms.values():
                self.assertEqual(
                    asdict(example),
                    asdict(
                        replace(
                            item,
                            scenario=replace(item.scenario, edit=example.scenario.edit),
                        )
                    ),
                )
            with self.assertRaises(ValueError):
                cross(
                    replace(
                        example,
                        scenario=replace(
                            example.scenario, edit="Use another reference"
                        ),
                    )
                )

    def test_no_target_scene_or_alias_can_leak(self):
        from rua_clause.queries import controlled, body, schedule, NOTICE
        from rua_relative.pairs import identifier

        jobs = schedule()
        cases = controlled()
        self.assertEqual(len(jobs), 96)
        self.assertEqual(sum(s.target == "STOP" for s in cases), 12)
        keys = set()
        for s in cases:
            base = body("test", s.sentence, "raw")
            altered = body("test", s.sentence, "scope")
            self.assertEqual(altered["messages"][-1]["content"], NOTICE + s.sentence)
            keys.update([identifier(base), identifier(altered)])
            altered["messages"][-1]["content"] = s.sentence
            self.assertEqual(base, altered)
        self.assertEqual(len(keys), len(jobs))

    def test_tampering_before_decision_is_detected(self):
        from replay_rua_clause import before

        pub = dict(
            request=dict(tick=3),
            proposal={},
            frame="x",
            actual=[[1]] * 5,
            commands=[[5]] * 5,
            result=dict(evidence=3, frames=[dict(tick=t, xy=0) for t in range(1, 5)]),
        )
        priv = dict(at=dict(change=1), poses=[[0]] * 5)
        expected = before(pub, priv)
        pub["commands"][4] = [8]
        self.assertEqual(before(pub, priv), expected)
        pub["commands"][3] = [4]
        self.assertNotEqual(before(pub, priv), expected)
        pub["request"]["tick"] = 2
        with self.assertRaises(ValueError):
            before(pub, priv)
