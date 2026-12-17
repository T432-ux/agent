"""Public simulation staging never edits a live source or trusts a partial file."""

from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import stage_rua_dojo_assets as api  # noqa: E402


class Staging(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.live, self.archive, self.output = (
            Path(d.name) / k for k in ("live", "staged", "copy")
        )
        for folder in (self.live, self.archive):
            (folder / "Assets").mkdir(parents=True)
        self.files = {
            f"Assets/{k}": (len(v), sha256(v).hexdigest())
            for k, v in {
                "a": b"ab",
                "b": b"ab",
                "c": b"cd",
                "d": b"cd",
                "e": b"ef",
            }.items()
        }
        (self.live / "Assets/a").write_bytes(b"ab")
        (self.archive / "Assets/e").write_bytes(b"ef")

    def find(self):
        return api.grouping(
            self.live, self.archive, self.output, self.files, self.files
        )

    def test_shared_payload_and_independent_source(self):
        options = self.find()
        self.assertEqual(len(options[0]), 3)
        with patch.object(api.data, "obtain", side_effect=AssertionError):
            api.build(self.output, *options)
        self.assertEqual((self.output / "Assets/b").read_bytes(), b"ab")
        self.assertFalse((self.output / "Assets/a").samefile(self.live / "Assets/a"))
        self.assertTrue((self.output / "Assets/a").samefile(self.output / "Assets/b"))
        self.assertFalse((self.output / "Assets/c").exists())
        self.assertFalse((self.live / "Assets/b").exists())
        self.assertEqual(len(self.find()[2]), 2)

    def test_fetch_once_and_resume_without_network(self):
        def local(root, path, info):
            self.assertEqual(info, self.files["Assets/c"])
            (root / path).write_bytes(b"cd")
            return 2

        with patch.object(api.data, "obtain", side_effect=local) as f:
            api.build(self.output, *self.find(), fetch=True, pause=0)
            api.build(self.output, *self.find(), fetch=True, pause=0)
            self.assertEqual(f.call_count, 1)
        self.assertTrue((self.output / "Assets/c").samefile(self.output / "Assets/d"))
        self.assertEqual(len(self.find()[2]), 3)

    def test_collect_error_and_keep_missing_file_missing(self):
        with patch.object(api.data, "obtain", side_effect=OSError("offline")):
            result = api.build(self.output, *self.find(), fetch=True, pause=0)
        self.assertEqual(result["failed"], 1)
        self.assertFalse((self.output / "Assets/d").exists())

    def test_unexpected_local_bytes_stop_preparation(self):
        api.build(self.output, *self.find())
        (self.output / "Assets/b").write_bytes(b"xx")
        with self.assertRaises(ValueError):
            self.find()
        self.assertEqual((self.live / "Assets/a").read_bytes(), b"ab")

    def test_reject_overlaps_and_escaping_paths(self):
        for x in [
            self.live,
            self.live.parent,
            self.live / "sub",
            self.archive / "sub",
            self.archive,
        ]:
            with self.assertRaises(ValueError):
                api.separate(self.live, self.archive, x)
        for k in ["/Assets/a", "Assets/../../x", "a"]:
            with self.assertRaises(ValueError):
                api.grouping(self.live, self.archive, self.output, [k], {})


if __name__ == "__main__":
    unittest.main()
