"""Test live replacement with deterministic thread barriers, never using a model."""

from dataclasses import replace
from pathlib import Path
import sys
from threading import Event
from time import monotonic_ns
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("scripts", "src", "scripts/rua_transfer")]
from rua_preview.session import Preview, Replaced  # noqa:E402
from rua_observe.current import Prepared, TOKEN, state_key  # noqa:E402
from sensing import Frame  # noqa:E402

HAND = (0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.07)


def frame(n):
    return Frame(np.ones((4, 4, 3), np.uint8), np.ones((4, 4)), np.eye(3), np.eye(4), n)


def example(f, q, model, blocked, epoch, stamp):
    f.points()
    return Prepared(
        state_key(f, q, model, blocked, epoch),
        stamp,
        f.step,
        None,
        {"messages": [{}, {"content": [{"text": "Request: " + TOKEN}]}]},
        {},
    )


class Updates(unittest.TestCase):
    def test_replace_after_packet_and_single_use(self):
        with Preview("27b", compute=example) as ui:
            ui.show(frame(1), HAND, 12)
            old = ui.say("old request")
            pkt = ui.take(old)
            seq = ui.say("new request")
            self.assertFalse(ui.finish(pkt))
            with self.assertRaises(Replaced):
                ui.take(old)
            fresh = ui.take(seq)
            self.assertFalse(ui.finish(replace(fresh)))
            self.assertTrue(ui.finish(fresh))
            self.assertFalse(ui.finish(fresh))
            with self.assertRaises(Replaced):
                ui.take(seq)
            retry = ui.say("later")
            pending = ui.take(retry)
            ui.show(frame(2), HAND, 12)
            self.assertFalse(ui.finish(pending))
            self.assertEqual(ui.take(retry).scene, 2)
            ui.cancel()
            with self.assertRaises(Replaced):
                ui.take(retry)

    def test_no_backlog_and_public_commands_stay_responsive(self):
        for interrupt in (False, True):
            entered, release = Event(), Event()

            def compute(f, *args):
                if f.step == 1:
                    entered.set()
                    if not release.wait(3):
                        raise AssertionError("Stuck producer")
                return example(f, *args)

            with Preview("27b", compute=compute, interrupt=interrupt) as ui:
                try:
                    ui.show(frame(1), HAND, 0)
                    self.assertTrue(entered.wait(2))
                    s = ui.say("A")
                    ui.cancel()
                    ui.show(frame(2), HAND, 0)
                    ui.show(frame(3), HAND, 0)
                    with self.assertRaises(Replaced):
                        ui.take(s, timeout=0)
                    s = ui.say("B")
                    with self.assertRaises(TimeoutError):
                        ui.take(s, timeout=0)
                finally:
                    release.set()
                pkt = ui.take(s)
                self.assertEqual(pkt.scene, 3)
                self.assertEqual(
                    pkt.body["messages"][-1]["content"][-1]["text"], "Request: B"
                )
                self.assertTrue(ui.finish(pkt))
                events = [(n, event) for n, event, _ in ui.history]
                self.assertEqual(
                    events,
                    [
                        (1, "start"),
                        (2, "skipped"),
                        (1, "interrupted" if interrupt else "discarded"),
                        (3, "start"),
                        (3, "ready"),
                    ],
                )

    def test_invalid_camera_or_arm_never_leaves_a_live_reply(self):
        with Preview("27b", compute=example) as ui:
            for i, diff in enumerate(
                (
                    dict(epoch=0),
                    dict(frame=frame(3)),
                    dict(hand=[0] * 7),
                    dict(captured=monotonic_ns() - 2_000_000_000),
                )
            ):
                ui.show(frame(3), HAND, 2 * i + 1)
                pkt = ui.take(ui.say("go"))
                with self.assertRaises(ValueError):
                    ui.show(**(dict(frame=frame(4), hand=HAND, epoch=2 * i + 1) | diff))
                self.assertFalse(ui.finish(pkt))
        self.assertFalse(ui.finish(pkt))
        with self.assertRaises(RuntimeError):
            ui.say("again")

    def test_expired_packet_and_worker_failure(self):
        def compute(f, *args):
            if f.step == 0:
                raise ValueError("no tag")
            return example(f, *args)

        with Preview("27b", compute=compute) as ui:
            ui.show(frame(0), HAND, 0)
            s = ui.say("go")
            with self.assertRaisesRegex(ValueError, "no tag"):
                ui.take(s)
            ui.show(frame(1), HAND, 0)
            p = ui.take(s)
            ui.max_age_ns = 1
            self.assertFalse(ui.finish(p))
            with self.assertRaisesRegex(ValueError, "Expired"):
                ui.take(ui.say("again"))
