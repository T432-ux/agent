"""A simulator reset is excludable only with matching contiguous evidence."""

from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from verify_rua_turns import excluded, evidence, grade  # noqa: E402
from report_rua_stage5 import late_checks  # noqa: E402
from report_rua_placement import centre  # noqa: E402


class MeasurementTests(unittest.TestCase):
    def test_already_started_proposal_is_never_counted_again(self):
        decision = dict(event="decision", response=dict(sent=0, end=100))
        self.assertEqual(late_checks([decision]), (0, 0.0))
        events = [
            decision,
            dict(
                event="approval",
                response=dict(
                    panel=dict(sent=200, end=2_000_200),
                    order=dict(scope=dict(sent=4_000_000, end=5_000_000), item=None),
                    end=5_000_000,
                ),
            ),
        ]
        self.assertEqual(late_checks(events), (2, 3.0))
        events[1]["response"]["panel"]["sent"] = 99
        with self.assertRaises(AssertionError):
            late_checks(events)

    def test_world_jaw_centre_rotates_with_public_link(self):
        self.assertEqual(
            centre(dict(left_ee_pose=[0, 0, 1, 1, 0, 0, 0]), "left"), (0.145, 0, 1)
        )
        t = 0.5**0.5
        x, y, z = centre(dict(right_ee_pose=[1, 0, 0, t, 0, 0, t]), "right")
        self.assertAlmostEqual(x, 1)
        self.assertAlmostEqual(y, 0.145)
        self.assertAlmostEqual(z, 0)
        with self.assertRaises(AssertionError):
            centre(dict(left_ee_pose=[0, 0, 0, 0, 0, 0, 0]), "left")


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        raw = (
            b"Success nums: 1, Fail nums: 0, Unstable nums: 0\n"
            b"Success nums: 1, Fail nums: 1, Unstable nums: 0\n"
            b"Unstable envs: [0]\n"
            b"Success nums: 1, Fail nums: 1, Unstable nums: 1\n"
            b"[main] removed resume manifest example (eval completed)\n"
        )
        self.data = [
            "test",
            {"protocol": {"development_ids": [], "layouts": ["a", "b", "c"]}},
            dict(
                eval_time=2,
                details={
                    "0": dict(layout_id=0, success=True),
                    "1": dict(layout_id=1, success=False),
                },
            ),
            [[], []],
            None,
            [[], []],
            evidence(raw),
        ]

    def test_only_final_reset_is_excluded(self):
        self.assertEqual(excluded(self.data, None), (2,))

    def test_public_cameras_replay_with_archive_proof_and_no_console_log(self):
        self.data[1]["protocol"]["profile"] = "27b"
        with TemporaryDirectory() as name:
            root = Path(name)
            with self.assertRaises(FileNotFoundError):
                grade(self.data, root)
            with patch(
                "verify_rua_turns.grade_menu", return_value={"all": {}, "rows": []}
            ) as replay:
                result = grade(self.data, root, archived_reset=True)
                self.assertEqual(result["unstable"], [2])
                self.assertIs(replay.call_args.args[1], root)
                self.assertEqual(replay.call_args.kwargs["excluded_tail"], (2,))
                self.data[-1]["completed"] = False
                with self.assertRaises(AssertionError):
                    grade(self.data, root, archived_reset=True)
                replay.assert_called_once()

    def test_no_inference_from_a_short_log(self):
        for mutation in (
            "incomplete",
            "missing",
            "error",
            "middle",
            "count",
            "history",
        ):
            with self.subTest(mutation=mutation):
                bad = deepcopy(self.data)
                if mutation == "incomplete":
                    bad[-1]["completed"] = False
                elif mutation == "missing":
                    bad[-1]["lines"].pop(-2)
                elif mutation == "error":
                    bad[2]["details"]["1"]["error"] = "policy failure"
                elif mutation == "middle":
                    bad[2]["details"]["1"]["layout_id"] = 2
                elif mutation == "count":
                    bad[2]["details"]["1"]["success"] = True
                else:
                    bad[4] = {}
                with self.assertRaises(AssertionError):
                    excluded(bad, None)


if __name__ == "__main__":
    unittest.main()
