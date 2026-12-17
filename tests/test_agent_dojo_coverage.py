"""Episode positions must not be confused with a full RoboDojo task."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from verify_rua_dojo_coverage import account, base, PRIMARY, schedule  # noqa:E402


def run(task, count, seed=0):
    return dict(
        task=task,
        seed=seed,
        observations=[
            dict(layout_id=i, success=i >= 25, score=float(i >= 25))
            for i in range(count)
        ],
    )


class Cells(unittest.TestCase):
    def setUp(self):
        self.caps = {"hold": {"base": 50}, "stack": {"base": 25, "random": 25}}

    def audit(self, runs):
        return account(runs, self.caps, [0, 1, 2])

    def test_checked_schedule_is_used(self):
        root = Path(__file__).resolve().parents[1]
        catalog = base.read(root / "docs/agent-rua/dojo/range/catalog.json")
        limits = schedule(catalog)
        self.assertEqual(len(limits), 42)
        self.assertEqual(sum("random" in parts for parts in limits.values()), 12)
        self.assertEqual(sum(sum(x.values()) for x in limits.values()) * 3, 6300)
        catalog["rules"]["EXPECTED_SEEDS"].pop()
        with self.assertRaises(AssertionError):
            schedule(catalog)

    def test_base_fifty_not_a_paired_task(self):
        a = self.audit({"long": run("stack", 50)})
        self.assertEqual(a["eligible_positions"], 25)
        self.assertEqual(a["beyond_cap"], 25)
        self.assertEqual(a["tasks_touched"], 1)
        self.assertEqual(a["task_seed_pairs_complete"], 0)
        self.assertEqual(a["initial_layout"]["native"], 0)
        self.assertEqual(
            a["by_task"]["stack"]["seeds"]["0"]["parts"]["base"]["success"], 0
        )

    def test_random_half_needs_same_seed(self):
        rs = {"only": run("stack", 25), "random": run("stack_random", 25, 1)}
        self.assertEqual(self.audit(rs)["task_seed_pairs_complete"], 0)
        rs["s0"] = run("stack_random", 25)
        self.assertEqual(self.audit(rs)["task_seed_pairs_complete"], 1)
        self.assertEqual(self.audit(rs)["tasks_finished"], 0)
        rs.update({str(s): run("hold", 50, s) for s in (2, 1, 0)})
        a = self.audit(rs)
        self.assertEqual(a["tasks_finished"], 1)
        self.assertEqual(a["initial_layout"]["n"], 2)
        self.assertEqual(a["total_observations"], 225)

    def test_simulator_zero_before_first_frame(self):
        row = run("hold", 1)
        row.update(aligned=False, policy_episodes=0)
        row["observations"][0]["error"] = "Missing primitive"
        v = self.audit({"startup": row})
        self.assertEqual(v["native_positions"], 1)
        self.assertEqual(v["eligible_positions"], 0)
        self.assertEqual(v["tasks_touched"], 0)
        self.assertEqual(v["initial_layout"]["n"], 0)
        self.assertEqual(
            v["unaligned"]["startup"]["results"][0]["error"], "Missing primitive"
        )

    def test_aligned_transport_failure_stays_in_denominator(self):
        row = run("hold", 1)
        row.update(aligned=True, policy_episodes=1)
        row["observations"][0]["error"] = "Model call timed out"
        v = self.audit({"timeout": row})
        self.assertEqual(v["native_positions"], 1)
        self.assertEqual(v["eligible_positions"], 1)
        self.assertEqual(v["initial_layout"]["n"], 1)
        self.assertEqual(v["initial_layout"]["native"], 0)

    def test_unmatched_restarts_are_not_spliced(self):
        row = run("stack", 50)
        row.update(aligned=False, policy_episodes=49)
        v = self.audit({"mismatch": row})
        self.assertEqual(v["native_positions"], 25)
        self.assertEqual(v["eligible_positions"], 0)
        self.assertEqual(v["beyond_cap"], 25)
        self.assertEqual(v["total_observations"], 50)
        self.assertEqual(v["initial_layout"]["n"], 0)

    def test_no_splicing_or_stressors(self):
        with self.assertRaises(ValueError):
            self.audit(dict(a=run("hold", 25), b=run("hold", 25)))
        with self.assertRaises(ValueError):
            self.audit(dict(a=run("hold_random", 25)))
        bad = run("hold", 2)
        bad["observations"][1]["layout_id"] = 0
        with self.assertRaises(AssertionError):
            self.audit(dict(a=bad))
        for label in (
            "q-base-27b-two",
            "range-12-27b-peer",
            "tap-start-27b",
            "pilot-j",
            "feedback27-one-c18-v2-b",
            "feedback27-dev-c18-v2",
            "grip-one-delay-watch",
        ):
            self.assertIsNone(PRIMARY.fullmatch(label))
        for label in (
            "range-00-27b",
            "range-23-27b-peer",
            "range-13-27b-peer",
            "base27-two-c18",
            "feedback27-two-c18-v2",
            "bottles27-local-c18",
            "ordered27-a-joined",
            "feedback27-one-c18-v2-joined",
            "base4-one",
        ):
            self.assertIsNotNone(PRIMARY.fullmatch(label))
