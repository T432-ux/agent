"""Camera freshness, dependency continuity and source-to-decoded-frame binding."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / 'src')]
from gento_agent.camera_cache import CameraCache
from gento_agent.camera import CameraClient
from gento_agent.control import ControlError


def nal(kind):
    return b'\x00\x00\x00\x01' + bytes([kind]) + b'abc'


class CameraTests(unittest.TestCase):
    def setUp(self):
        self.now = 1.
        self.cache = CameraCache(clock=lambda: self.now)

    def feed(self, stamp, payload=None):
        self.cache.ingest('head_left', payload or nal(7)+nal(8)+nal(5), stamp, source_age_s=.01)

    def test_requires_keyframe_and_rejects_stale_data(self):
        self.feed(1, nal(1))
        with self.assertRaises(ControlError):
            self.cache.snapshot(['head_left'])
        self.feed(2)
        self.assertTrue(self.cache.snapshot(['head_left'])['head_left']['ready'])
        self.now += .6
        with self.assertRaises(ControlError):
            self.cache.snapshot(['head_left'])

    def test_gap_and_backwards_timestamp_require_new_keyframe(self):
        self.feed(1)
        self.feed(200_000_000, nal(1))
        with self.assertRaises(ControlError):
            self.cache.snapshot(['head_left'])
        self.feed(210_000_000)
        self.feed(209_000_000, nal(1))
        with self.assertRaises(ControlError):
            self.cache.snapshot(['head_left'])

    def test_exact_source_packet_binding_with_real_official_stream(self):
        capture = ROOT / 'observations/extension_20261112/cameras_initial'
        manifest = json.loads((capture / 'manifest.json').read_text())
        row = manifest['views']['head_left']
        data = (capture / row['stream_file']).read_bytes()
        for unit in row['access_units']:
            self.feed(unit['timestamp_ns'], data[unit['offset']:unit['offset']+unit['size']])
        view = self.cache.snapshot(['head_left'])['head_left']
        client = CameraClient.__new__(CameraClient)
        client.calibration = json.loads((ROOT / 'config/calibration/index.json').read_text())
        with tempfile.TemporaryDirectory() as temp:
            result = client.decode_frame('head_left', view, temp)
            self.assertEqual(result['source_timestamp_ns'], row['access_units'][-1]['timestamp_ns'])
            self.assertEqual((result['width'], result['height']), (1280, 720))
            self.assertGreater(Path(result['artifact']).stat().st_size, 10000)
            self.assertFalse(result['camera_to_robot_extrinsics_verified'])


if __name__ == '__main__':
    unittest.main()
