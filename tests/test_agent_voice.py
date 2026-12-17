"""Causal audio input without a device, network, or speech model."""

from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_voice.listener import (  # noqa: E402
    Detector,
    Listener,
    ATTACK,
    BLOCK,
    TRAIL,
    TIMEOUT,
    cancel,
)


class Recognizer:
    def create_stream(self):
        return self

    def accept_waveform(self, rate, samples):
        self.rate = rate
        self.last = samples

    def input_finished(self):
        self.complete = True

    def is_ready(self, stream):
        return False

    def get_result(self, stream):
        return "改用红色的托盘" if getattr(self, "complete", False) else "改用"


class VoiceTests(unittest.TestCase):
    def test_single_click_and_short_silence_are_not_turns(self):
        d = Detector()
        self.assertEqual(d.sample(0.1), "")
        self.assertEqual(d.sample(0), "")
        self.assertFalse(d.active)
        self.assertEqual([d.sample(0.2) for _ in range(ATTACK)].count("onset"), 1)
        self.assertFalse(any(d.sample(0) for _ in range(TRAIL - 1)))
        d.sample(0.3)
        self.assertFalse(any(d.sample(0) for _ in range(TRAIL - 1)))
        self.assertEqual(d.sample(0), "end")
        self.assertFalse(d.active)

    def test_no_streaming_prefix_is_a_final_instruction(self):
        model = Recognizer()
        d = Listener(model)
        events = []
        for i in range(6 + TRAIL):
            d.feed(
                np.full(BLOCK, 0.1 if i < 6 else 0, dtype=np.float32),
                lambda key, t: events.append((i, key, t)),
            )
        self.assertEqual(
            events,
            [
                (1, "onset", ""),
                (1, "partial", "改用"),
                (5 + TRAIL, "final", "改用红色的托盘"),
            ],
        )
        self.assertEqual(model.rate, 16000)

    def test_timeout_reports_empty_instead_of_a_prefix(self):
        d = Listener(Recognizer())
        events = []
        for _ in range(TIMEOUT):
            d.feed(np.ones(BLOCK, dtype=np.float32), lambda k, t: events.append((k, t)))
        self.assertEqual(events[-1], ("final", ""))
        self.assertTrue(cancel(events[-1][-1]))

    def test_stop_or_silence_do_not_select_a_target(self):
        for t in ("", "停止。", "不要动", "请先停一下", "CANCEL", "stop"):
            self.assertTrue(cancel(t))
        self.assertFalse(cancel("移到绿色托盘"))
        d = Listener(Recognizer())
        for x in [
            np.zeros(48, dtype=np.float32),
            np.ones(BLOCK),
            np.full(BLOCK, np.nan, dtype=np.float32),
        ]:
            with self.assertRaises(ValueError):
                d.feed(x, lambda k, t: None)
