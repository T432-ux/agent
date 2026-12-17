"""A transient native change must not certify a successful return."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from verify_rua_settle import HOLD, MODES, score, summary  # noqa: E402


def trial(mode="direct", lost=(), excursion=0.0):
    phases = ["settle"] * 10 + ["infer"] * 16
    phases.extend(["above", "down", "close"])
    if mode == "ramp":
        phases.extend(["sweep"] * 14)
    phases.append("turn")
    if mode == "dwell":
        phases.extend(["damp"] * 8)
    phases.extend(["open", "exit", "clear"])
    phases.extend(["settle_after"] * 20)
    cs = [
        dict(phase=p, action=HOLD.copy(), step=i, proprio=[0.0] * 8)
        for i, p in enumerate(phases, 1)
    ]
    native = [
        dict(
            step=i,
            native=i > len(cs) - 24 and i - len(cs) not in lost,
            poses=dict(
                stove_pos=[0.0, 0.0, 0.0],
                cup_pos=[excursion if i == 32 else 0.0, 0.0, 0.0],
            ),
        )
        for i in range(len(cs) + 1)
    ]
    run = dict(
        controls=cs,
        native=native,
        mode=mode,
        command="FA",
        public=dict(
            status="returned", reason=None, marks=[dict(phase=p) for p in phases]
        ),
    )
    return run, dict(controls=cs[:26]), dict(native_trace=native[:27]), {"stove"}


class TestSettling(unittest.TestCase):
    def test_keep_after_return(self):
        for m in MODES:
            with self.subTest(mode=m):
                self.assertTrue(score(*trial(m))["clean"])
                self.assertFalse(score(*trial(m, lost={0}))["clean"])
                self.assertTrue(score(*trial(m, lost={0}))["transient"])
                partial = score(*trial(m, lost={-14}))
                self.assertTrue(partial["native"] and partial["stable"])
                self.assertFalse(partial["maintained"] or partial["clean"])

    def test_non_target_motion_counts_even_if_returned(self):
        self.assertTrue(score(*trial(excursion=0.015))["clean"])
        result = score(*trial(excursion=0.016))
        self.assertTrue(result["maintained"])
        self.assertFalse(result["clean"])
        self.assertEqual(result["others"], {"cup_pos": 0.016})

    def test_malformed_timing_rejected(self):
        for idx in (0, 10, 26, -1):
            data = trial()
            data[0]["controls"][idx]["phase"] = "invalid"
            with self.subTest(idx=idx), self.assertRaises(AssertionError):
                score(*data)
        data = trial()
        data[0]["mode"] = "ramp"
        with self.assertRaises(AssertionError):
            score(*data)

    def test_compare_once_per_physical_case(self):
        rows = []
        for i in range(7):
            rows.append(
                dict(
                    task=39,
                    model="27b",
                    command="FA",
                    state=i,
                    modes={
                        k: score(*trial(k, lost={0} if i < 6 and k == "direct" else ()))
                        for k in MODES
                    },
                )
            )
        result = summary(rows)["27b-39"]["modes"]
        self.assertEqual(result["direct"]["clean"], 1)
        self.assertEqual(result["dwell"]["against_direct"], {"01": 6, "11": 1})
        self.assertEqual(result["ramp"]["p"], 0.03125)
        self.assertEqual(result["direct"]["p"], 1)
