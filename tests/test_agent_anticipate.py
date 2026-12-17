"""A query proposed from a speech prefix cannot authorize a servo command."""

from dataclasses import asdict
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from rua_anticipate.prefix import Reader  # noqa: E402
from verify_rua_anticipate import check_prefix, pairing, base  # noqa: E402


def utterance():
    r = Reader()
    r.update(0, 0.2, [("onset", "")])
    r.update(1, 0.2, [])
    r.update(2, 0.0, [("partial", "改成蓝色方块")])
    for i in range(3, 8):
        r.update(i, 0, [])
    return r


def proof():
    r = utterance()
    r.update(8, 0, [])
    partial = r.candidate()
    a = dict(
        blocks=[dict(done=i * 10, level=0.2 if i < 2 else 0) for i in range(18)],
        events=[dict(index=2, kind="partial", text=partial.words)],
    )
    c = dict(draft=asdict(partial), words=[partial.words], queued=81, accepted=190)
    return a, c, dict(index=0), dict(index=17, at=170, text=partial.words)


class SpeechPrefix(unittest.TestCase):
    def test_wait_for_the_final(self):
        r = utterance()
        self.assertIsNone(r.candidate())
        r.update(8, 0, [])
        q = r.candidate()
        self.assertFalse(r.confirms(q, q.words))
        r.update(9, 0, [("final", q.words)])
        self.assertTrue(r.confirms(q, q.words))
        self.assertFalse(r.confirms(q, "改成红色方块"))
        self.assertIsNone(r.candidate())
        r.update(10, 0.2, [("onset", "")])
        self.assertFalse(r.confirms(q, q.words))

    def test_reject_resumption_or_change_even_if_text_reverts(self):
        for level, events in ((0.23, []), (0.0, [("partial", "不对")])):
            r = utterance()
            r.update(8, 0.0, [])
            q = r.candidate()
            r.update(9, level, events)
            r.update(10, 0, [("final", q.words)])
            self.assertFalse(r.confirms(q, q.words))
        with self.assertRaises(ValueError):
            r.update(12, 0, [])

    def test_before_silence_requires_more_context(self):
        r = Reader()
        r.update(0, 0.4, [("onset", ""), ("partial", "好")])
        r.update(1, 0.2, [])
        for i in range(2, 12):
            r.update(i, 0, [])
            self.assertIsNone(r.candidate())
        r.update(12, 0, [])
        self.assertEqual(r.candidate().words, "好")

    def test_independent_checker_rejects_omitted_audio_or_changes(self):
        check_prefix(*proof())
        for change in ("packet", "resumed", "partial", "final", "future", "cancel"):
            a, c, on, end = proof()
            if change == "packet":
                c["draft"]["observed"] = 7
            elif change == "resumed":
                a["blocks"][9]["level"] = 0.3
            elif change == "partial":
                a["events"].append(dict(index=13, kind="partial", text="不对"))
            elif change == "final":
                end["text"] = "请停下"
            elif change == "future":
                c["queued"] = 79
            elif change == "cancel":
                c["words"][0] = c["draft"]["words"] = a["events"][0]["text"] = end[
                    "text"
                ] = "请停下"
            with self.assertRaises(AssertionError):
                check_prefix(a, c, on, end)
        a, c, on, end = proof()
        c["accepted"] = None
        end["text"] = "请停下"
        check_prefix(a, c, on, end)

    def test_holding_does_not_authorize_another_pick(self):
        self.assertIsNone(pairing(dict(text="AB", holding=True)))
        self.assertEqual(pairing(dict(text="B", holding=True)), "HB")
        self.assertEqual(pairing(dict(text="X", holding=True)), "XX")
        self.assertIsNone(pairing(dict(text="B", holding=False)))
        self.assertTrue(base.cancel("先停下来"))
        self.assertTrue(base.cancel("取消后续动作"))
