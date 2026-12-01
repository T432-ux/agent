import copy
import tempfile
import unittest
from pathlib import Path

import numpy as np

from gpt_g1.desk_marker import ROOT, read
from gpt_g1.desk_marker_contact import measure_closed_pad, relative_height_proposal
from gpt_g1.desk_marker_wrist import PROFILE


class RelativeHeightTests(unittest.TestCase):
    def setUp(self):
        self.profile=read(PROFILE)
        self.packets=read(ROOT/'runs/g1_desk_retry_20261106/current_closed_contact/packets.json')
        self.reference=measure_closed_pad(self.packets,self.profile,empty_raw_samples=[120.]*5)
        self.row=read(ROOT/'data/20261106_111031_subtask_01_marker_adaptive/execution/precontact_wrist.json')
        self.nominal=.6069084470349704

    def proposal(self,row):
        return relative_height_proposal(row,self.nominal,self.reference,self.profile,
                                        now_s=row['packet']['captured_monotonic_s'])

    def test_recorded_empty_grasp_has_height_error_and_bounded_supported_correction(self):
        result=self.proposal(self.row)
        self.assertGreater(result['nominal_pad_above_marker_m'],.014)
        self.assertGreater(result['extra_descent_m'],.007)
        self.assertLessEqual(result['extra_descent_m'],.012)
        self.assertGreaterEqual(min(result['visible_finger_table_clearance_m']),.010-1e-9)
        self.assertFalse(result['absolute_camera_tcp_accuracy_verified'])
        other=read(ROOT/'data/20261106_111031_subtask_01_marker_adaptive/execution/alignment_observation_1_wrist.json')
        self.assertLess(abs(self.proposal(other)['target_z_m']-result['target_z_m']),.002)

    def test_holding_or_repeated_empty_reference_is_rejected(self):
        with self.assertRaises(ValueError):measure_closed_pad(self.packets,self.profile,empty_raw_samples=[117.]*5)
        with self.assertRaises(ValueError):measure_closed_pad([self.packets[0]]*5,self.profile,empty_raw_samples=[120.]*5)

    def test_stale_unpaired_and_wrong_device_observations_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'expired'):
            relative_height_proposal(self.row,self.nominal,self.reference,self.profile,
                                    now_s=self.row['packet']['captured_monotonic_s']+.4)
        for field,value in [('source_pair_verified',False),('camera','head')]:
            row=copy.deepcopy(self.row);row['packet'][field]=value
            with self.assertRaises(ValueError):self.proposal(row)

    def test_missing_finger_depth_cannot_authorize_lowering(self):
        row=copy.deepcopy(self.row)
        with tempfile.TemporaryDirectory() as directory:
            depth=np.load(row['packet']['depth_artifact']);depth[213:282,331:365]=0
            artifact=Path(directory)/'missing.npy';np.save(artifact,depth)
            row['packet']['depth_artifact']=str(artifact)
            with self.assertRaisesRegex(ValueError,'finger depth'):self.proposal(row)

    def test_shaft_outside_gripping_interval_is_rejected_without_midpoint_centering(self):
        row=copy.deepcopy(self.row)
        row['geometry']['object_center_camera_candidate_m']=(np.array(row['geometry']['point_camera_m'])
            -np.array(row['geometry']['axis_camera'])*.20).tolist()
        with self.assertRaisesRegex(ValueError,'endpoint'):self.proposal(row)


if __name__=='__main__':unittest.main()
