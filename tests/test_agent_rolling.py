"""Both causal windows must work at every phase and restart on camera gaps."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_wrist_stream import RollingPads, STRIDES, reduce  # noqa: E402


def edge(a, b):
    return {"left": a, "right": -b, "confidence": [0.9, 0.9]}


class RollingTests(unittest.TestCase):
    def setUp(self):
        self.tracker = RollingPads(int, edge)

    def test_two_strides_at_all_phases(self):
        self.assertEqual(STRIDES, (1, 6))
        for i in range(150):
            results = self.tracker.update(i, i)
            for s, result in zip(STRIDES, results, strict=True):
                if i < 8 * s:
                    self.assertIsNone(result)
                else:
                    self.assertEqual(
                        result, reduce([edge(a, a + s) for a in range(i - 8 * s, i, s)])
                    )

    def test_index_discontinuity_discards_all_old_samples(self):
        for i in range(53):
            self.tracker.update(i, i)
        for start in (55, 63, 0):
            self.assertEqual(self.tracker.update(start, 1), [None, None])
            for j in range(1, 9):
                out = self.tracker.update(start + j, j + 1)
            self.assertEqual(out[0]["samples"][0], edge(1, 2))
            self.assertIsNone(out[1])


if __name__ == "__main__":
    unittest.main()
