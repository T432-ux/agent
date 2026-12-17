"""Test the information boundary between a spoken edit and future motion."""

from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace as Obj
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in ("scripts/rua_stream", "scripts/rua_transfer", "scripts", "src")
]
from rua_relative.plan import parse  # noqa: E402


def piece(x=0.0, y=0.0, z=0.042):
    return Obj(xy=(x, y), width=0.04, length=0.053, z=z)


def frame(tick, *xy):
    return Obj(tick=tick, match=lambda _: piece(*xy), fingerprint=str(tick))


class Arm:
    def __init__(self):
        self.epoch = 0
        self.original = {"A": piece(), "B": piece(), "C": piece()}
        self.reference = {"A": (0.0, 0.0)}
        self.program = parse("AAR16CAL12", self.original)
        self.progress = 1
        self.move = self.program[1]
        self.holding = True
        self.commands = []
        self.done = False

    def interrupt(self, tick):
        self.epoch += 1
        self.state = "waiting"

    def accept(self, tick, epoch, key):
        if self.epoch != epoch:
            raise AssertionError("Dispatched to an old instruction")
        self.commands.append((tick, key))
        self.state = "updated"

    def stop(self, why):
        self.state = "stopped"
        self.done = True


@unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
class MotionTests(unittest.TestCase):
    def test_signed_directions_and_ambiguous_displacements(self):
        from rua_compass.track import direction

        for vector, expected in [
            ((0.017, 0), "R"),
            ((0, 0.078), "U"),
            ((-0.04, 0.009), "L"),
            ((-0.003, -0.035), "D"),
        ]:
            self.assertEqual(direction(vector), expected)
        for bad in (
            (0.015, 0),
            (0.079, 0),
            (0.04, 0.011),
            (0, 0),
            (0, float("nan")),
            (1,),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                direction(bad)

    def test_two_stable_observations_and_missing_frames(self):
        from rua_compass.track import Watch

        watch = Watch(3, piece(), (0.0, 0.0))
        for t in range(3, 6):
            self.assertIsNone(watch.feed(t, frame(t, 0.04)))
        self.assertIsNone(watch.base)
        for t in range(6, 10):
            self.assertIsNone(watch.feed(t, frame(t)))
        self.assertEqual(watch.origin.tick, 8)
        for t in [10, 11, 13, 14]:
            self.assertIsNone(watch.feed(t, frame(t, -0.04)))
        self.assertIsNone(watch.feed(15, None))
        self.assertIsNone(watch.feed(16, frame(16, -0.04, 0, 0.085)))
        self.assertEqual(watch.log[-1]["status"], "uncertain")
        for t in [17, 18]:
            self.assertIsNone(watch.feed(t, frame(t, -0.04)))
        slide = watch.feed(19, frame(19, -0.04))
        self.assertEqual((slide.direction, slide.observed), ("L", 19))
        for t, m in [(19, 19), (20, 18)]:
            with self.assertRaises(ValueError):
                watch.feed(t, frame(m))

    def test_the_same_request_cannot_determine_the_direction(self):
        from rua_compass.cases import generate, PARTS
        from rua_compass.decision import request, INVERSE

        seen = set()
        for split, (_, n) in PARTS.items():
            cases = generate(split)
            self.assertEqual(len(cases), 3 * n)
            for group in range(n):
                rows = [x for x in cases if x.group == group]
                self.assertEqual(len(rows), 3)
                self.assertEqual(len({str(x.scenario.layout) for x in rows}), 1)
                self.assertEqual(len({x.delay for x in rows}), 1)
                a, b = [x.scenario for x in rows if x.condition == "slide"]
                self.assertNotIn(str(a.layout), seen)
                seen.add(str(a.layout))
                self.assertEqual(
                    (a.text, a.first, a.second, a.edit),
                    (b.text, b.first, b.second, b.edit),
                )
                self.assertEqual(request(a.edit, "local"), request(b.edit, "local"))
                self.assertEqual(tuple(-f for f in a.force), b.force)
                self.assertEqual(INVERSE[a.changed[2]], b.changed[2])
                self.assertEqual(a.changed[3], b.changed[3])

    def test_response_and_observation_are_both_mandatory(self):
        from rua_compass.decision import bind

        a = Arm()
        for word, seen, code in [
            ("same 14", "L", "CAL14"),
            ("same 14", "R", "CAR14"),
            ("opposite 14", "L", "CAR14"),
            ("right 14", "L", "CAR14"),
        ]:
            self.assertEqual(
                bind(a.program, 1, True, word, seen, images=word == "right 14"),
                "AAR16" + code,
            )
        for text, obs, held, img in [
            ("same 14", None, True, False),
            ("same 14", "L", False, False),
            ("same 14", "D", True, True),
            ("left 14", "R", True, False),
            ("opposite 7", "R", True, False),
        ]:
            with self.assertRaises(ValueError):
                bind(a.program, 1, held, text, obs, images=img)

    def listen(self, mode, values, *, stop_at=None):
        from rua_compass.simulation import Listener
        from rua_compass.mail import Inbox
        from rua_relative.pairs import identifier

        def ask(payload):
            return dict(
                text="opposite 14",
                request_sha256=identifier(payload),
                sent=1,
                first=2,
                end=3,
                input_tokens=17,
                output_tokens=3,
            )

        a = Arm()
        with Inbox(ask) as box:
            actor = Listener(
                a, 3, "against its next slide by 14 cm", "local", mode, box
            )
            for t, x in enumerate(values, 3):
                if t == stop_at:
                    a.interrupt(t)
                actor.sample(t, frame(t, x) if x is not None else None)
            return a, actor.report(), box.finish()

    def test_early_response_is_held_and_late_response_is_revocable(self):
        sequence = [0.0] * 7 + [0.036] * 10
        a, r, req = self.listen("overlap", sequence)
        self.assertEqual((req["tick"], req["read"], r["evidence"]), (3, 8, 12))
        self.assertEqual(a.commands, [(12, "AAR16CAL14")])
        a, r, req = self.listen("serial", sequence)
        self.assertEqual((req["tick"], req["read"]), (12, 17))
        self.assertEqual(a.commands, [(17, "AAR16CAL14")])
        a, _, _ = self.listen("serial", sequence, stop_at=16)
        self.assertFalse(a.commands)
        a, _, _ = self.listen("serial", sequence[:10] + [None] + sequence[11:])
        self.assertEqual(a.state, "stopped")
        self.assertFalse(a.commands)
        for mode in ("overlap", "serial", "image"):
            a, r, _ = self.listen(mode, [0.0] * 35)
            self.assertEqual(a.state, "stopped")
            self.assertIsNone(r["evidence"])
            self.assertFalse(a.commands)

    def test_reject_corrupt_clock_and_preemptive_dispatch(self):
        from rua_compass.judge import timing
        from rua_compass.mail import PERIOD_NS

        pub = dict(
            commands=[1, 1, 1],
            request=dict(tick=1, read=2, reply=dict(sent=51_000_000, end=100_500_000)),
            timing=dict(
                starts=[0, 50_000_000, 100_000_000],
                commands=[450_000, 51_000_000, 101_000_000],
                period_ns=PERIOD_NS,
            ),
        )
        stats = timing(pub, dict(change=1), 2)
        self.assertEqual((stats["hold_ms"], stats["resume_ms"]), (1.0, 51.0))
        pub["request"]["reply"]["end"] = 101_000_001
        with self.assertRaises(ValueError):
            timing(pub, dict(change=1), 2)
        pub["timing"]["commands"][0] = 50_000_001
        with self.assertRaisesRegex(ValueError, "Broken control clock"):
            timing(pub, dict(change=1), 2)
