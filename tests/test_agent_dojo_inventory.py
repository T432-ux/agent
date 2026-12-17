"""Local material completeness and protocol inheritance have separate evidence."""

from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import rua_dojo_inventory as inv  # noqa: E402
from verify_rua_parallax import registration  # noqa: E402


def entry(data):
    return len(data), sha256(data).hexdigest()


class InventoryTests(unittest.TestCase):
    def test_positions_match_native_quota(self):
        catalog = inv.base.read(inv.base.REPORT / "range/catalog.json")
        slots = inv.schedule(catalog)
        rows = list(inv.positions(slots, range(3)))
        self.assertEqual(len({r[0] for r in rows}), 6300)
        first = list(inv.positions(slots, range(3), 1))
        self.assertEqual(len(first), 162)
        self.assertEqual(first, rows[:162])
        self.assertEqual(sum(k.endswith("_random") for _, k, _, _ in rows), 900)
        self.assertTrue(all(i < 25 for _, k, _, i in rows if k.endswith("_random")))
        with self.assertRaises(ValueError):
            list(inv.positions(slots, [0], 51))
        with self.assertRaises(ValueError):
            list(inv.positions(slots, [3]))

    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name) / "live"
        self.staged = Path(d.name) / "staging"
        self.root.mkdir()
        self.payload = json.dumps(
            {
                "Ground": {"materials": {"default": "tile"}},
                "Table": {"default": "cloth"},
                "Room": {"default": "floor"},
                "Background": {"category_name": "grey"},
            }
        ).encode()
        self.assets = [
            "Assets/" + k
            for k in (
                "ASSET_VERSION.json",
                "Robots/x5/a",
                "Sensor/b",
                "Material/Base/c",
                "Material/tile/x",
                "Material/cloth/y",
                "Room/floor/red",
                "Background/grey/a",
            )
        ]
        self.targets = list(inv.positions({"lift": {"base": 2}}, [0]))
        self.files = {t[0]: entry(self.payload) for t in self.targets} | {
            k: entry(k.encode()) for k in self.assets
        }

    def put(self, root, path, data):
        f = root / path
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_bytes(data)

    def test_existing_and_duplicated_layouts_do_not_request_network(self):
        self.put(self.root, self.targets[0][0], self.payload)
        with patch.object(inv.data, "obtain", side_effect=AssertionError):
            inv.stage(self.root, self.staged, self.targets, self.files, interval=0)
        self.assertEqual((self.staged / self.targets[1][0]).read_bytes(), self.payload)
        self.assertFalse((self.root / self.targets[1][0]).exists())
        with self.assertRaises(ValueError):
            inv.stage(
                self.root, self.root / "dup", self.targets, self.files, interval=0
            )

    def test_needs_every_dependency_and_rechecks_its_digest(self):
        for t in self.targets:
            self.put(self.staged, t[0], self.payload)
        for rel in self.assets[:-1]:
            self.put(self.root, rel, rel.encode())

        def summary():
            return inv.inspect(self.root, self.staged, self.targets, self.files)

        self.assertEqual(summary()["layouts_with_assets"], 0)
        self.assertEqual(summary()["verified_layouts"], 2)
        self.assertEqual(summary()["missing_assets"], 1)
        self.put(self.root, self.assets[-1], self.assets[-1].encode())
        self.assertEqual(summary()["layouts_with_assets"], 2)
        self.put(self.root, self.assets[0], b"$" * len(self.assets[0]))
        with self.assertRaises(ValueError):
            summary()

    def test_competition_robot_does_not_appear_in_layout(self):
        targets = list(inv.positions({"play_tic_tac_toe": {"base": 1}}, [0]))
        layout = targets[0][0]
        self.files[layout] = entry(self.payload)
        self.put(self.staged, layout, self.payload)
        for p in self.assets:
            self.put(self.root, p, p.encode())
        peer = "Assets/Robots/franka/robot_config.yml"
        self.assertFalse(inv.companions("one_franka"))
        self.assertEqual(
            inv.companions("make_kong_random"), inv.companions("make_kong")
        )
        with self.assertRaisesRegex(ValueError, "franka"):
            inv.inspect(self.root, self.staged, targets, self.files)
        self.files[peer] = entry(b"config")
        with self.assertRaisesRegex(ValueError, "Traj"):
            inv.inspect(self.root, self.staged, targets, self.files)
        motion = "Assets/Traj/RoboDojo/play_tic_tac_toe/3_8.pkl"
        self.files[motion] = entry(b"motion")
        self.put(self.root, motion, b"motion")
        self.assertEqual(
            inv.inspect(self.root, self.staged, targets, self.files)[
                "layouts_with_assets"
            ],
            0,
        )
        self.put(self.root, peer, b"config")
        self.assertEqual(
            inv.inspect(self.root, self.staged, targets, self.files)[
                "layouts_with_assets"
            ],
            1,
        )
        self.put(self.root, "task/RoboDojo/config/_task.yml", b"")
        with self.assertRaisesRegex(ValueError, "Changed"):
            inv.peer_audit(self.root)

    def test_absent_layout_is_never_counted(self):
        r = inv.inspect(self.root, self.staged, self.targets, self.files)
        self.assertEqual(r["positions"], 2)
        self.assertEqual(r["verified_layouts"], 0)
        self.assertEqual(r["layouts_with_assets"], 0)

    def test_resume_needs_the_same_original_and_runtime(self):
        tags = {"a": "one", "b-joined": "two"}
        attempt = dict(parts=["a", "a-b"], runtime={})
        self.assertEqual(registration("a-joined", tags, [attempt]), "a")
        self.assertEqual(registration("b-joined", tags, []), "b-joined")
        for name, history in [
            ("other-joined", [attempt]),
            ("a-joined", []),
            ("a-joined", [attempt, attempt]),
            ("a-joined", [dict(attempt, runtime={"a-b": {}})]),
        ]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                registration(name, tags, history)


if __name__ == "__main__":
    unittest.main()
