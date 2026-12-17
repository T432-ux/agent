"""An abrupt shutdown must not destroy completed or partial simulation evidence."""

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_runs import begin, restarts, store  # noqa: E402
from verify_rua_stream import check_restart  # noqa: E402


class RestartTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name) / "append"
        self.m = {"cases": [1, 2, 3], "version": {"axis": (1, 0, 0)}}
        self.assertEqual(begin(self.root, self.m, False), 0)

    def write_case(self, n, record):
        folder = self.root / f"{n:03}"
        folder.mkdir()
        store(folder / "record.json", record)

    def test_partial_images_and_prefix_survive_retry(self):
        old = {"pixels": [1, 2, 3]}
        self.write_case(0, old)
        partial = self.root / "001"
        partial.mkdir()
        frame = partial / "screen-00.png"
        frame.write_bytes(b"partial")
        self.assertEqual(begin(self.root, self.m, True), 1)
        self.assertTrue((self.root / "000" / "record.json").exists())
        self.assertFalse(partial.exists())
        self.write_case(1, {"ok": False})
        self.assertEqual(begin(self.root, self.m, True), 2)
        log = restarts(self.root)
        self.assertEqual(len(log), 2)
        check_restart([old, {"ok": False}, {}], log)
        with self.assertRaises(AssertionError):
            check_restart([old, {"ok": True}, {}], log)
        next(self.root.glob("partial-*/screen-00.png")).write_bytes(b"new")
        with self.assertRaises(ValueError):
            restarts(self.root)

    def test_no_overwrites_or_cherrypicking(self):
        self.write_case(1, {})
        with self.assertRaises(ValueError):
            begin(self.root, self.m, True)
        self.write_case(0, {})
        self.write_case(2, {})
        with self.assertRaises(ValueError):
            begin(self.root, self.m, True)
        with self.assertRaises(FileExistsError):
            begin(self.root, self.m, False)

    def test_no_protocol_drift_or_silent_truncation(self):
        with self.assertRaises(ValueError):
            begin(self.root, dict(self.m, version={}), True)
        self.write_case(0, {"a": 1})
        begin(self.root, self.m, True)
        (self.root / "000" / "record.json").write_text("{}")
        with self.assertRaises(ValueError):
            begin(self.root, self.m, True)

    def test_an_interrupted_first_case_is_disclosed(self):
        self.assertEqual(begin(self.root, self.m, True), 0)
        check_restart([{}, {}, {}], restarts(self.root))

    def test_libero_three_record_bundle(self):
        folder = self.root.parent / "bundle"
        m = {"tasks": [1, 2]}
        begin(folder, m, False)
        (folder / "000").mkdir()
        for i, key in enumerate(("public", "trace", "judge")):
            store(folder / "000" / (key + ".json"), [i])
        self.assertEqual(begin(folder, m, True), 1)
        check_restart([[[0], [1], [2]], []], restarts(folder))
