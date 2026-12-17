"""The layout inventory must not silently replace missing assets or trials."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_rua_materials as audit  # noqa: E402


class TestRelease(unittest.TestCase):
    def setUp(self):
        self.entries = list(audit.positions({"lift": {"base": 2}}, [0]))
        self.files = {k: [100, "f" * 64] for k, *_ in self.entries}
        self.files["Assets/Robots/x5/support.usd"] = [190, "a" * 64]

    def test_names_and_content_are_both_bound(self):
        a = audit.summarize(self.entries, self.files)
        self.assertEqual(a["layout_bytes"], 200)
        self.assertEqual(a["required_assets"], 1)
        self.assertEqual(a["groups"]["0/lift"]["resolved"], 2)
        self.assertEqual(a["verified_hash"], a["layout_inventory_hash"])
        self.files["Assets/Robots/x5/support.usd"][1] = "c" * 64
        b = audit.summarize(self.entries, self.files)
        self.assertNotEqual(a["asset_hash"], b["asset_hash"])
        self.assertEqual(a["verified_hash"], b["verified_hash"])

    def test_duplicate_or_missing_layout(self):
        with self.assertRaises(AssertionError):
            audit.summarize(self.entries * 2, self.files)
        self.files.pop(self.entries[0][0])
        with self.assertRaises(AssertionError):
            audit.summarize(self.entries, self.files)

    def test_extra_layout_or_invalid_path(self):
        for key in (
            audit.data.PREFIX + "1/lift_0.json",
            "other/4",
            "Assets//fake",
            "Assets/../unverified",
            "Assets/dir\\name",
        ):
            with self.subTest(key=key), self.assertRaises(AssertionError):
                audit.summarize(self.entries, self.files | {key: [1, "f" * 64]})

    def test_real_inventory_matches_quota(self):
        counts = audit.verify(audit.REPORT)
        self.assertEqual(counts["paths"], 12827)
        self.assertEqual(counts["distinct_payloads"], 9370)
        self.assertEqual(sum(counts["second_robot_files"].values()), 330)
        with self.assertRaises(ValueError):
            audit.verify(audit.REPORT, pack=True)
