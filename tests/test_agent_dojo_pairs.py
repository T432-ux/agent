"""Keep route comparisons, memory changes and missing actions auditable."""

from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from compare_rua_dojo import paired  # noqa: E402
from rua_dojo.records import (  # noqa: E402
    capture,
    check_failure,
    slots,
    CUDA_FAILURE,
    TIMEOUT,
)
from rua_kit_cache.placement import (  # noqa: E402
    configured,
    placement,
    KEY,
    UNIFIED,
    SPLITS,
)
from rua_pairs import matched  # noqa: E402
from verify_rua_dojo import check_runtime  # noqa: E402


def pair():
    plan = dict(
        layouts=["a", "b", "c"],
        task="example",
        profile="27b",
        seed=1,
        development_ids=[],
        software={"simulator": {"local_materials": {}, "unified_memory": "0"}},
    )
    baseline = [
        dict(
            layout=i,
            instructions=["one"],
            colour_order={"matched": i != 2},
            native=i < 2,
        )
        for i in range(3)
    ]
    trial = deepcopy(baseline)
    trial[1]["native"] = False
    trial[2]["native"] = True
    return (plan, baseline, [1, 2, 3]), (
        deepcopy(plan) | dict(adapter="AgentFeedback"),
        trial,
        [3, 4, 3],
    )


class PairTests(unittest.TestCase):
    def test_transitions_include_equal_marginal_totals(self):
        record = paired(*pair())
        all_cases = record["complete"]
        self.assertEqual(all_cases["counts"], dict(both=1, lost=1, gained=1, neither=0))
        self.assertEqual(all_cases["mcnemar_two_sided"], 1)
        self.assertEqual(all_cases["difference_pp"], 0)
        self.assertEqual(record["identical_initial_frames"], 1)
        self.assertEqual(record["diagnostic_matched_order"]["n"], 2)
        self.assertEqual(record["diagnostic_matched_order"]["difference_pp"], -50)

    def test_exact_two_sided(self):
        a = dict.fromkeys(range(8), False)
        b = dict.fromkeys(range(8), True)
        self.assertEqual(matched(a, a)["mcnemar_two_sided"], 1)
        self.assertEqual(matched(a, b)["mcnemar_two_sided"], 2 / 256)
        self.assertEqual(matched(b, a)["difference_pp"], -100)

    def test_do_not_impute_or_coerce(self):
        for a, b in (({}, {}), ({1: True}, {0: False}), ({1: 0.5}, {1: False})):
            with self.subTest(a=a), self.assertRaises((ValueError, TypeError)):
                matched(a, b)

    def test_reject_incompatible_or_partial_pairs(self):
        for change in (
            lambda after: after[1][1].update(instructions=["different"]),
            lambda after: after[1][2].update(layout=1),
            lambda after: after[0].update(development_ids=[0]),
            lambda after: after[0].update(layouts=["b", "a", "c"]),
            lambda after: after[0]["software"]["simulator"].update(unified_memory="1"),
            lambda after: after[1].pop(),
        ):
            old, new = pair()
            change(new)
            with self.subTest(change=change), self.assertRaises(ValueError):
                paired(old, new)

    def test_runtime_allows_only_declared_placement(self):
        base = {"profile": "27b", "software": {"simulator": {}}, "task": "old"}
        original, _ = pair()
        meta = original[0]["software"]
        altered = dict(base, software=meta, tensor_placement=placement(18))
        check_runtime(base, altered)
        with self.assertRaises(AssertionError):
            check_runtime(base, altered | {"task": "new"})
        altered["tensor_placement"]["pattern"] = "different"
        with self.assertRaises(AssertionError):
            check_runtime(base, altered)
        self.assertEqual(configured({KEY: SPLITS[18], UNIFIED: "0"}), placement(18))
        for opts in ({KEY: SPLITS[18], UNIFIED: "1"}, {KEY: "unexpected"}):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                configured(opts)

    def test_native_rpc_failure_kept_without_synthetic_command(self):
        with TemporaryDirectory() as d:
            p = Path(d) / "part"
            (p / "000").mkdir(parents=True)
            (p / "000/rgb-0000.npz").write_bytes(b"frame")
            (p / "policy.log").write_text(TIMEOUT)
            (Path(d) / "service-part.log").write_text(CUDA_FAILURE)
            (path,) = slots(p)
            entry = capture(path)
            official = dict(success=False, score=0, error=TIMEOUT, layout_id=7)
            record = check_failure(entry, official, 7)
            self.assertEqual(record["terminal"], "service_error")
            self.assertIsNone(record["steps"])
            self.assertFalse(path.exists())
            for changed in (
                dict(success=True),
                dict(layout_id=8),
                dict(error=""),
                dict(score=1),
            ):
                with self.subTest(changed=changed), self.assertRaises(ValueError):
                    check_failure(entry, official | changed, 7)
            (p / "000/rgb-0002.npz").write_bytes(b"second")
            with self.assertRaises(ValueError):
                capture(path)
            (p / "002").mkdir()
            with self.assertRaises(ValueError):
                slots(p)


if __name__ == "__main__":
    unittest.main()
