"""Check microphone causality, fresh camera data and contrastive choices."""

from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in (
        "scripts/rua_voice",
        "scripts/rua_stream",
        "scripts/rua_transfer",
        "scripts",
        "src",
    )
]

from rua_relative.plan import parse  # noqa: E402


def part(x=0.0, y=0.0):
    return Obj(xy=(x, y), width=0.04, length=0.053, z=0.042, box=(80, 80, 25, 25))


def arm():
    shapes = {k: part() for k in "ABC"}
    plan = parse("AAR16CAL12", shapes)
    robot = Obj(
        program=plan,
        move=plan[1],
        original=shapes,
        reference={"A": (0.0, 0.0)},
        progress=1,
        holding=True,
        epoch=1,
        state="waiting",
        done=False,
        accept=Mock(),
        interrupt=Mock(),
        stop=Mock(),
    )
    return robot


def shot(tick, x):
    import numpy as np

    rgb = np.zeros((190, 190, 3), dtype=np.uint8)
    a = 80 + round((x or 0) * 1000)
    rgb[80:105, a : a + 25, 1] = 200
    return Obj(
        tick=tick,
        rgb=rgb,
        fingerprint=str(tick),
        match=lambda _: None if x is None else part(x),
    )


@unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
class EchoTests(unittest.TestCase):
    def test_scenes_independently_cross_the_word_and_the_motion(self):
        from rua_echo.scenes import SPLITS, make

        layouts = set()
        for split, (_, count) in SPLITS.items():
            rows = make(split)
            self.assertEqual(len(rows), count * 5)
            for i in range(count):
                group = {r.variant: r for r in rows if r.layout_index == i}
                a, b, c = [group[x] for x in ("out", "mirror", "reword")]
                self.assertEqual(len({repr(x.case.layout) for x in group.values()}), 1)
                self.assertNotIn(repr(a.case.layout), layouts)
                layouts.add(repr(a.case.layout))
                self.assertEqual(
                    (a.case.edit, a.voice, a.speed), (b.case.edit, b.voice, b.speed)
                )
                self.assertEqual(a.motion, c.motion)
                self.assertNotEqual(a.which, c.which)
                self.assertNotEqual(a.case.changed, b.case.changed)
                self.assertEqual(b.case.changed, c.case.changed)
                self.assertEqual(len(group["single"].motion), 1)
                self.assertEqual(group["pause"].which, "pause")
                self.assertIn(a.voice, (0, 4) if split == "pilot" else (1, 2, 3))

    def test_endpoints_hide_both_intervening_directions(self):
        from rua_echo.evidence import History, prompt, apply

        strips = []
        robot = arm()
        for x in (0.038, -0.038):
            h = History(part(), (0, 0))
            for i, u in enumerate([0.0] * 3 + [x] * 5 + [0.0] * 3):
                h.add(shot(i, u))
            self.assertEqual(len(h.slides), 2)
            a = prompt("ends", h, "第一次", "m")
            b = prompt("film", h, "第一次", "m")
            c = prompt("track", h, "第一次", "m")
            self.assertEqual(a[2], [0, None, None, None, 10])
            self.assertEqual(b[2], [0, 2, 5, 8, 10])
            self.assertEqual(c[1:], (None, None))
            self.assertEqual(c[0]["messages"][-1]["content"], "第一次")
            strips.append((a, b, c))
            self.assertEqual(
                apply(robot, "track", "first 15", h.slides),
                "AAR16CA" + ("R" if x > 0 else "L") + "15",
            )
            self.assertEqual(
                apply(robot, "track", "last 15", h.slides),
                "AAR16CA" + ("L" if x > 0 else "R") + "15",
            )
            with self.assertRaises(ValueError):
                h.add(shot(12, 0))
        self.assertEqual(strips[0][0], strips[1][0])
        self.assertNotEqual(strips[0][1], strips[1][1])
        self.assertEqual(strips[0][2], strips[1][2])

    def test_no_speculative_resumption_or_old_answers(self):
        from rua_echo.episode import Update
        from rua_echo.evidence import apply

        for mode, text in (
            ("track", "first 16"),
            ("film", "left 12"),
            ("track", "above 14"),
        ):
            with self.assertRaises(ValueError):
                apply(arm(), mode, text, [])
        self.assertEqual(apply(arm(), "track", "STOP", []), "X")
        for kind in ("new_speech", "moved", "epoch"):
            a = arm()
            mail = Mock()
            mail.ready.return_value = None
            u = Update(a, "track", "local", mail, 4)
            u.message(4, "onset", "")
            for i in range(4, 14):
                if i == 9:
                    u.message(i, "final", "第一次十五厘米")
                if i < 13:
                    mail.send.assert_not_called()
                u.observe(i, shot(i, 0 if i < 7 else 0.04))
            mail.send.assert_called_once()
            self.assertEqual(mail.send.call_args.args[0], 13)
            mail.ready.return_value = "first 15"
            if kind == "new_speech":
                u.message(14, "onset", "")
            else:
                if kind == "epoch":
                    a.epoch += 1
                u.observe(14, shot(14, 0 if kind == "moved" else 0.04))
            a.accept.assert_not_called()
            if kind != "epoch":
                a.stop.assert_called_once()

    def test_packet_replay_cannot_be_shifted_or_silently_shortened(self):
        from copy import deepcopy
        import numpy as np
        from rua_echo.sound import Audio, validate, BLOCK

        data = {
            k: np.full(5 * BLOCK, v, dtype="<i2")
            for k, v in (("input", 11), ("reply", 22))
        }
        with patch("rua_echo.sound.Listener") as listener:
            calls = []

            def receive(x, emit):
                if not calls:
                    emit("onset", "")
                calls.append(True)

            listener.return_value.feed.side_effect = receive
            with Audio(None, data) as audio:
                audio.play(0, "reply")
                audio.play(0, "input")
                audio.receive(0)
                audio.receive(1)
        info = audio.evidence()
        self.assertEqual(validate(info, data, False), 1)
        for error in ("skip", "tick", "packet", "word"):
            bad = deepcopy(info)
            if error == "skip":
                bad["delivery"].clear()
            elif error == "tick":
                bad["delivery"][0]["tick"] += 1
            elif error == "packet":
                bad["record"]["blocks"][1][0] = "0" * 64
            else:
                bad["delivery"][0]["text"] = "cancel"
            with self.assertRaises(ValueError):
                validate(bad, data, False)

    def test_partial_words_and_earlier_actions_never_count_as_recovery(self):
        from rua_echo.judge import check_delivery

        pub = dict(
            audio=dict(
                delivery=[
                    dict(kind="onset", tick=1),
                    dict(kind="final", tick=2, text="暂停"),
                ]
            ),
            events=[dict(event="hold", holding=True, tick=1)],
            timing=None,
            commands=[[1]] * 8,
            update=dict(
                tick=1,
                words=["暂停"],
                samples=[dict(tick=i) for i in range(1, 8)],
                sent=None,
                read=None,
                applied=None,
            ),
            request=None,
        )
        self.assertIsNone(check_delivery(pub, dict(change=1)))
        pub["commands"][-1] = [2]
        with self.assertRaisesRegex(ValueError, "Old command"):
            check_delivery(pub, dict(change=1))
        pub["request"] = dict(tick=5)
        pub["update"]["sent"] = 5
        with self.assertRaisesRegex(ValueError, "partial"):
            check_delivery(pub, dict(change=1))
        pub["update"]["words"] = ["别暂停"]
        with self.assertRaisesRegex(ValueError, "transcript"):
            check_delivery(pub, dict(change=1))
