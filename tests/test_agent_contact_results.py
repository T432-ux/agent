"""Keep actuation, simulator scores, claims and timings independent."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_rua_contact_results as results  # noqa: E402
import report_rua_progress as progress  # noqa: E402


def movie():
    return dict(
        steps=10,
        holds={"0": 5, "7": 2},
        fps=25,
        frames=18,
        cameras={
            cam: dict(
                sha256="ab" * 32,
                frames=11,
                errors={str(i): 0.27 + abs(i) for i in range(-2, 3)},
            )
            for cam in results.CAMERAS
        },
    )


def data():
    p = dict(
        profile="27b",
        engine="compat-6.0.1",
        tensor_placement=dict(cpu_blocks=18),
        layouts=["a", "b", "c"],
        development_ids=[0],
        task="example",
        adapter="Tool",
        seed=2,
    )
    observed = [
        dict(layout=0, dev=True, steps=4, claimed=True, native=True),
        dict(layout=1, dev=False, steps=2, claim=True, native=False),
        dict(layout=2, dev=False, steps=0, claimed=False, native=False),
    ]
    return p, observed


class ContactResultsTests(unittest.TestCase):
    def test_zero_offset_must_be_unique_for_every_camera(self):
        meta = movie()
        results.verify_timing(meta)
        v = next(iter(meta["cameras"].values()))
        v["errors"]["-1"] = v["errors"]["0"]
        with self.assertRaises(AssertionError):
            results.verify_timing(meta)

    def test_video_offsets_compare_matched_ticks_when_first_frame_drops(self):
        meta = movie()
        for camera in meta["cameras"].values():
            pairs = {}
            for k in camera["errors"]:
                offset = int(k)
                zero = [12, 1, 1, 1, 1] if offset >= 0 else [1] * 4
                shifted = [z + abs(offset) for z in zero]
                pairs[k] = {"zero": zero, "shifted": shifted}
                camera["errors"][k] = sum(shifted) / len(shifted)
            camera["paired"] = pairs
            # Lower unpaired error is possible when a noisy boundary frame drops.
            self.assertLess(camera["errors"]["-1"], camera["errors"]["0"])
        results.verify_timing(meta)
        delta = next(iter(meta["cameras"].values()))["paired"]["-1"]
        for wrong in ([1] * 3, [2] * 4, [3] * 4, [-1] + [1] * 3):
            delta["zero"] = wrong
            with self.subTest(wrong=wrong), self.assertRaises(AssertionError):
                results.verify_timing(meta)

    def test_video_offsets_check_reported_means_and_zero_against_itself(self):
        for issue in ("self", "reported"):
            meta = movie()
            camera = next(iter(meta["cameras"].values()))
            camera["paired"] = {
                k: {"zero": [0.27] * 5, "shifted": [v] * 5}
                for k, v in camera["errors"].items()
            }
            results.verify_timing(meta)
            if issue == "self":
                camera["paired"]["0"]["zero"][0] += 0.001
            else:
                camera["errors"]["-1"] += 0.001
            with self.subTest(issue=issue), self.assertRaises(AssertionError):
                results.verify_timing(meta)

    def test_hold_is_outside_physical_steps(self):
        for holds in ({"0": 7.0}, {"11": 7}, {"5": 6}, {"05": 7}, {"6": 7, "7": 0}):
            with self.subTest(holds=holds), self.assertRaises(AssertionError):
                results.verify_timing(dict(movie(), holds=holds))

    def test_missing_camera_is_not_a_successful_replay(self):
        meta = movie()
        meta["cameras"].popitem()
        with self.assertRaises(AssertionError):
            results.verify_timing(meta)

    def test_claim_without_success_and_success_in_development(self):
        r = results.record("test", *data())
        self.assertEqual(
            (r["moves"], r["false_claim"], r["native"], r["new_success"]), (2, 1, 1, 0)
        )
        md = progress.manipulation(
            ({"a": {"records": [r]}}, dict(starts=1, success=0, actions=0, abstained=1))
        )
        self.assertIn("| 2/3 | 1/3（33.3%） | 1 | 1 | 0/2（0.0%） |", md)
        with self.assertRaises(AssertionError):
            progress.manipulation(({"a": {"records": [dict(r, new_success=2)]}}, {}))

    def test_three_seed_sum_requires_same_policy_and_aligned_data(self):
        sample = dict(
            task="stack_blocks_by_language",
            observed=50,
            policy_episodes=50,
            aligned=True,
            source_version="same",
            native=31,
        )
        data = {i: dict(sample, seed=i) for i in range(3)}
        total = progress.completed_ordered
        self.assertEqual(total({"runs": data}), (93, 150))
        self.assertIsNone(total({"runs": {0: data[0], 2: data[2]}}))
        for update in (
            dict(seed=0),
            dict(source_version="other"),
            dict(aligned=False),
            dict(observed=49),
            dict(policy_episodes=49),
        ):
            self.assertIsNone(total({"runs": data | {1: data[1] | update}}))

    def test_stages_preserve_disjoint_failure_counts_and_overlapping_flags(self):
        blocked = dict(
            route="AX",
            text=["A", "X"],
            moved=False,
            revised=True,
            recovered=False,
            stable=False,
            native=False,
            complete=False,
            confirmed=False,
            ever=False,
            wrong_motion=False,
            false_confirmation=False,
        )
        operand = dict(blocked, route="A", revised=False)
        invalid = dict(operand, text=["B", "A1>A1"], route="B")
        motion = dict(operand, moved=True, text=["A", "GAE"])
        lost = dict(motion, confirmed=True, ever=True, false_confirmation=True)
        accepted = dict(lost, native=True, false_confirmation=False)
        strict = dict(
            accepted, stable=True, complete=True, recovered=True, revised=True
        )
        bins = progress.outcome_counts(
            [blocked, operand, invalid, motion, lost, accepted, strict]
        )
        self.assertEqual(
            [
                bins[k]
                for k in (
                    "decline_tool",
                    "decline_parameter",
                    "other_block",
                    "stopped",
                    "false_confirmation",
                    "native_only",
                    "strict",
                )
            ],
            [1] * 7,
        )
        self.assertEqual(
            [bins[k] for k in ("failed", "before", "lost", "recovered")], [5, 3, 1, 1]
        )
        for changed in (
            dict(strict, wrong_motion=True),
            dict(strict, ever=False),
            dict(lost, moved=False),
            dict(blocked, text=["A", "G"]),
        ):
            with self.subTest(bad=changed), self.assertRaises(AssertionError):
                progress.phase(changed)

    def test_missing_duplicate_and_development_mismatch(self):
        p, rows = data()
        for changed in [
            rows[:-1],
            rows[:2] + rows[:1],
            rows[::-1],
            [dict(r, dev=False) for r in rows],
        ]:
            with self.assertRaises(AssertionError):
                results.record("test", p, changed)
