"""One-bit review interruption must respect real request boundaries and the old gate."""

from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in (
        "scripts",
        "src",
        "scripts/rua_stream",
        "scripts/rua_transfer",
    )
]
from verify_rua_recall import notified  # noqa: E402


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.log = [
            dict(
                seq=28,
                received=90,
                completed=100,
                valid=False,
                committed=None,
                update=dict(accepted=25, notified=26, cleared=98),
            ),
            dict(end=None),
        ]
        self.rows = [
            dict(
                tick=28,
                phase="return",
                events=[
                    dict(event="decision", response=dict(sent=10, end=75)),
                    dict(event="review_revoked"),
                ],
            )
        ]

    def test_scope_is_after_first_proposal_only(self):
        self.assertTrue(notified(self.log, self.rows))
        self.rows[0]["events"] = [dict(event="select")]
        self.assertFalse(notified(self.log, self.rows))

    def test_late_notice_cannot_be_claimed_as_early(self):
        self.log[0]["update"]["notified"] = 80
        self.assertFalse(notified(self.log, self.rows))

    def test_reject_inconsistent_times_extra_reviews_or_dispatch(self):
        for k, v in [("accepted", 27), ("cleared", 89)]:
            log = deepcopy(self.log)
            log[0]["update"][k] = v
            with self.assertRaises(AssertionError):
                notified(log, self.rows)
        self.log[0]["committed"] = 99
        with self.assertRaises(AssertionError):
            notified(self.log, self.rows)
        self.log[0]["committed"] = None
        self.rows[0]["events"].append(dict(event="approval"))
        with self.assertRaises(AssertionError):
            notified(self.log, self.rows)

    @unittest.skipUnless(find_spec("numpy") and find_spec("cv2"), "X5 client required")
    def test_permission_never_granted_from_marker(self):
        from rua_recall.controller import Controller
        from rua_dojo.arm import Blocked

        with TemporaryDirectory() as path:
            marker = Path(path) / "review.revoked"
            calls = []
            policy = Controller("27b", Path(path) / "000", authorize=calls.append)
            policy.authorize("first")
            marker.touch(exist_ok=False)
            with self.assertRaises(Blocked):
                policy.authorize("stale")
            self.assertEqual(policy.notes[-1]["event"], "review_revoked")
            marker.unlink()
            fresh = Controller("27b", Path(path) / "001", authorize=calls.append)
            fresh.authorize("second")
            self.assertEqual(calls, ["first", "second"])
