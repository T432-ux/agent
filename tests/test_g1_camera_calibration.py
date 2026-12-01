import copy
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

from gpt_g1.g1_camera_calibration import intrinsic_parameters, manufacturer_candidates, sensor_candidate
from gpt_g1.g1_rgbd import matched_rgbd, stream_status
from gpt_g1.g1_perception import CameraGeometry, normalized_camera_points, deproject_depth_pixels
from gpt_g1.agent_contracts import AgentError

spec = importlib.util.spec_from_file_location('sensor_export', Path(__file__).resolve().parents[1]/'scripts/g1_export_realsense_calibration.py')
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)


class CameraCalibrationTests(unittest.TestCase):
    def test_inverse_brown_matches_robot_sdk_over_three_camera_fields(self):
        path = Path(__file__).parent/'fixtures/g1_realsense_deprojection.json'
        fixture = json.loads(path.read_text())
        for name, row in fixture['cameras'].items():
            profile = row['profile']
            camera = CameraGeometry(width=profile['width'], height=profile['height'],
                matrix=profile['matrix'], distortion=profile['distortion'], base_from_camera=np.eye(4),
                depth_scale_m=.001, calibration_id='independent_sdk_numeric_fixture',
                distortion_model='inverse_brown_conrady')
            with self.subTest(camera=name):
                actual = normalized_camera_points(row['pixels'], camera)
                np.testing.assert_allclose(actual, np.array(row['points_at_one_m'])[:, :2], atol=2e-7, rtol=0)

    def test_unsupported_or_inconsistent_distortion_model_rejected(self):
        from dataclasses import replace
        camera = CameraGeometry(848, 480, [[430,0,424],[0,431,240],[0,0,1]],
                                [0,0,0,0,0], np.eye(4), .0001, 'synthetic')
        for modified in (replace(camera, distortion_model='fisheye'),
                         replace(camera, distortion_model='inverse_brown_conrady', distortion=[]),
                         replace(camera, distortion_model='none', distortion=[.1,0,0,0,0])):
            with self.assertRaises(AgentError):
                modified.validate()
        plain = replace(camera, distortion_model='none')
        np.testing.assert_allclose(normalized_camera_points([[424,240],[854,671]], plain), [[0,0],[1,1]])

    def test_aligned_source_z_recovers_color_points_with_rotated_optical_axes(self):
        from dataclasses import replace
        from scipy.spatial.transform import Rotation
        # Independent forward geometry: transform points, project in color,
        # then attach the original depth-camera Z as alignment does.
        t = np.eye(4)
        t[:3, :3] = Rotation.from_euler('xyz', [.025, -.017, .004]).as_matrix()
        t[:3, 3] = [-.06, .002, .003]
        source = np.array([[.10,.03,.50],[-.08,.12,.65],[.02,-.09,.35]])
        color = source@t[:3,:3].T+t[:3,3]
        uv = color[:,:2]/color[:,2,None]*500+[640,400]
        camera = CameraGeometry(1280,800,[[500,0,640],[0,500,400],[0,0,1]],[],np.eye(4),.001,
            'analytic_source_z_fixture',distortion_model='none',depth_value_frame='depth_optical',color_from_depth=t)
        np.testing.assert_allclose(deproject_depth_pixels(uv,source[:,2],camera),color,atol=1e-12)
        naive = deproject_depth_pixels(uv,source[:,2],replace(camera,depth_value_frame='color_optical'))
        self.assertGreater(np.max(np.linalg.norm(naive-color,axis=1)), .003)
        with self.assertRaises(AgentError):
            replace(camera,color_from_depth=None).validate()

    def intrinsic(self):
        return {'intrinsic': {'fx': 430., 'fy': 431., 'ppx': 424., 'ppy': 240.,
                'distortion_model': 'plumb bob', 'k1': 1., 'k2': 2., 'k3': 3., 'p1': 4., 'p2': 5.}}

    def sensor_export(self):
        p = {'width': 848, 'height': 480, 'matrix': [[430, 0, 424], [0, 431, 240], [0, 0, 1]]}
        return {'schema': 'g1_realsense_sensor_export_v1', 'errors': [], 'cameras': {
            'hand_left': {'serial': 'L', 'depth_scale_m': .0001,
                'depth_scale_source': 'device.depth_sensor.get_depth_scale',
                'color': copy.deepcopy(p), 'depth': copy.deepcopy(p),
                'color_from_depth': {'target_from_source': np.eye(4).tolist()},
                'rgb_depth_registered': True, 'camera_to_robot_verified': True}}}

    def test_distortion_json_order_is_not_opencv_order(self):
        self.assertEqual(intrinsic_parameters(self.intrinsic())['distortion'], [1., 2., 4., 5., 3.])

    def test_factory_extrinsics_column_major_and_direction(self):
        raw = SimpleNamespace(rotation=[0., 1., 0., -1., 0., 0., 0., 0., 1.], translation=[.1, .2, .3])
        result = exporter.extrinsics_dict(raw)
        t = np.asarray(result['target_from_source'])
        np.testing.assert_allclose(t @ [1, 0, 0, 1], [.1, 1.2, .3, 1])
        self.assertEqual(result['to_frame'], 'color_optical')

    def test_device_parameters_do_not_prove_publisher_or_hand_eye(self):
        r = sensor_candidate(self.sensor_export(), 'hand_left', expected_serial='L', expected_dimensions=(848, 480))
        self.assertEqual(r['depth_scale_m'], .0001)
        for field in ('usable_for_motion', 'validated_for_device', 'rgb_depth_registered',
                      'publication_association_verified', 'camera_to_robot_verified'):
            self.assertFalse(r[field])

    def test_swapped_wrist_stale_resolution_and_guessed_scale_rejected(self):
        for mutate in (lambda r: r.update(serial='R'),
                       lambda r: r['color'].update(width=424),
                       lambda r: r.update(depth_scale_source='assumed_mm'),
                       lambda r: r.update(depth_scale_m=float('nan'))):
            data = self.sensor_export(); mutate(data['cameras']['hand_left'])
            with self.assertRaises(ValueError):
                sensor_candidate(data, 'hand_left', expected_serial='L', expected_dimensions=(848, 480))

    def test_manufacturer_bundle_preserves_unresolved_frames_and_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)
            (p/'rs_camera_info.json').write_text(json.dumps({'d405': {'name': 'hand_left', 'SN': 'L'}}))
            (p/'hand_left_intrinsic_params.json').write_text(json.dumps(self.intrinsic()))
            extrinsic = {'extrinsic': {'rotation_matrix': np.eye(3).tolist(), 'translation_vector': [.01, .02, .03]}}
            (p/'hand_left_extrinsic_params.json').write_text(json.dumps(extrinsic))
            result = manufacturer_candidates(p, {'hand_left': (848, 480)})
        camera = result['cameras']['hand_left']
        self.assertIsNone(camera['depth_scale_m'])
        self.assertIsNone(camera['mount_link'])
        self.assertIsNone(camera['extrinsic_direction'])
        self.assertEqual(camera['serial'], 'L')
        self.assertEqual(len(result['source_files']), 3)
        self.assertFalse(result['usable_for_motion'])

    def test_wrist_timestamp_skew_is_visible_but_not_silently_accepted(self):
        def frame(stamp):
            return {'packet_identity': [40, stamp+100, stamp], 'source_timestamp_raw': stamp,
                    'received_monotonic_s': 10., 'frame_count': 20}
        history = {'hand_left': [frame(1773034168194829824)],
                   'hand_left_depth': [frame(1773034168194525952)]}
        status = stream_status(history, 10.1)['hand_left']
        self.assertTrue(status['depth']['fresh'])
        self.assertFalse(status['paired'])
        self.assertEqual(status['sequence_match_diagnostic']['depth_minus_rgb_source_ticks'], -303872)
        self.assertFalse(status['sequence_match_diagnostic']['usable_as_verified_pair'])
        self.assertIsNone(matched_rgbd(history, 'hand_left', 'hand_left_depth', 10.1))
        self.assertNotIn('sequence_match_diagnostic', stream_status(history, 11.)['hand_left'])

    def test_missing_devices_cannot_produce_fake_scale_or_success(self):
        # Adapter has no streaming API; the exporter must not open or stop streams.
        rs = SimpleNamespace(context=lambda: SimpleNamespace(query_devices=lambda: []))
        config = {s: {'name': 'hand_'+s, 'SN': s} for s in ('left', 'right')}
        result = exporter.collect(rs, config)
        self.assertEqual(result['cameras'], {})
        self.assertEqual(len(result['errors']), 2)
        self.assertEqual(result['streams_opened'], 0)

    def test_unsupported_device_does_not_hide_working_wrist_serials(self):
        class Devices:
            def __len__(self): return 3
            def __getitem__(self, index):
                if index == 1:
                    raise RuntimeError('MIPI extension control unavailable')
                return SimpleNamespace(get_info=lambda key: 'L' if index == 0 else 'R')
        rs = SimpleNamespace(context=lambda: SimpleNamespace(query_devices=lambda: Devices()),
                             camera_info=SimpleNamespace(serial_number='serial_number'))
        devices, errors = exporter.enumerate_devices(rs)
        self.assertEqual(set(devices), {'L', 'R'})
        self.assertEqual(errors[0]['device_index'], 1)
        self.assertEqual(len(errors), 1)

    def test_publisher_profile_override_preserves_identity_and_rejects_swaps(self):
        devices = {'d405_1': {'name': 'hand_left', 'SN': 'L', 'width': '848', 'height': '480', 'fps': '30'}}
        streams = {'d405_1': {'name': 'hand_left', 'width': '848', 'height': '480', 'fps': '15',
                              'publish': True, 'depthEnable': True}}
        result = exporter.configured_profiles(devices, streams)
        self.assertEqual(result['d405_1']['fps'], '15')
        self.assertEqual(result['d405_1']['SN'], 'L')
        self.assertEqual(devices['d405_1']['fps'], '30')
        streams['d405_1']['name'] = 'hand_right'
        with self.assertRaises(ValueError):
            exporter.configured_profiles(devices, streams)


if __name__ == '__main__':
    unittest.main()
