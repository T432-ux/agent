"""Exercise corrupt/erased EEPROM handling against the actual captured bytes."""
import json
from pathlib import Path
import struct
import sys
import unittest
import zlib

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from export_gmsl_calibration import parse_module


class CalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows=json.loads((ROOT/'config/calibration/gmsl_factory/raw.json').read_text())['devices']
        cls.data={Path(r['device']).name:bytes.fromhex(r['hex']) for r in rows}

    def test_stereo_identity_and_metric_units(self):
        result=parse_module(self.data['video12'])
        self.assertEqual(result['serial'],'I08291093')
        self.assertEqual(result['left']['model_id'],2)
        self.assertEqual((result['left']['width'],result['left']['height']),(2560,1984))
        self.assertAlmostEqual(result['left']['fx'],973.7711678887,places=9)
        self.assertAlmostEqual(result['stereo']['baseline_m'],.059878956514457744,places=12)
        self.assertEqual(result,parse_module(self.data['video13']))

    def test_mono_erased_stereo_is_absent(self):
        for name,serial in [('video14','H130M-I08205664'),('video15','H130M-I08205515')]:
            result=parse_module(self.data[name])
            self.assertEqual(result['serial'],serial)
            self.assertEqual(result['left']['model_id'],1)
            self.assertEqual(len(result['left']['D']),8)
            self.assertIsNone(result['right'])
            self.assertIsNone(result['stereo'])

    def test_single_bit_corruption_is_rejected(self):
        for offset in [0x60,0x65,0xc5,0x120,0x160,0x220,0x268]:
            damaged=bytearray(self.data['video12']);damaged[offset]^=1
            with self.subTest(offset=offset),self.assertRaises(ValueError):parse_module(damaged)

    def test_bad_rotation_rejected_even_with_updated_crc(self):
        damaged=bytearray(self.data['video12'])
        struct.pack_into('<d',damaged,0x220,2.)
        struct.pack_into('<I',damaged,0x280,zlib.crc32(damaged[0x220:0x280]))
        with self.assertRaisesRegex(ValueError,'orthonormal'):parse_module(damaged)

    def test_truncated_data_rejected(self):
        with self.assertRaisesRegex(ValueError,'644'):parse_module(self.data['video12'][:640])


if __name__=='__main__':unittest.main()
