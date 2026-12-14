import base64
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from gpt_g1.agent_client import ServiceClient
from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_tool import AgentTools
from gpt_g1.g1_backend import G1Backend
from gpt_g1.g1_rgbd import configured_stream_geometry


class SyntheticCameraTransport:
    """Exercise the read-only service path without a native SDK connection."""
    can_command = False
    command_count = 0
    publisher_count = 0

    def __init__(self, config, cache, log_dir, *, commands_enabled):
        if commands_enabled or "head_depth" not in config["camera_topics"]:
            raise AssertionError("This test transport is RGB-D read-only")
        self.rgbd_stream_geometry = configured_stream_geometry(config)
        self.cache = cache
        self.sequence = 0
        self.cache.clock = lambda: 1000. + self.sequence

    def open(self, *, cameras):
        if not cameras:
            raise AssertionError("Missing camera subscription")

    def bind_owner(self):
        pass

    def close(self):
        pass

    def camera_frame_history(self):
        self.sequence += 1
        geometry = self.rgbd_stream_geometry['head']
        width, height = geometry['width'], geometry['height']
        rgb = np.zeros((height, width, 3), dtype=np.uint8)
        raw = np.full((height, width), 950, dtype='<u2')
        column = 300 + self.sequence * 5
        rgb[250:300, column:column+90] = [189, 42, 21]
        raw[250:300, column:column+90] = 500
        packet = dict(width=width, height=height, encoding='UNCOMPRESSED',
                      frame_count=self.sequence, packet_identity=(self.sequence,)*3,
                      received_monotonic_s=self.cache.clock(), source_timestamp_raw=self.sequence)
        return {'head': [dict(packet, color_format='RGB', payload=rgb.tobytes())],
                'head_depth': [dict(packet, color_format='RS2_FORMAT_Z16', payload=raw.tobytes())]}


def serve_synthetic_camera():
    from gpt_g1.__main__ import main
    with patch('gpt_g1.g1_transport.NativeG1Transport', SyntheticCameraTransport):
        raise SystemExit(main())


class ServiceMeasurementTests(unittest.TestCase):
    def test_jsonl_camera_subscription_bitpacked_mask_and_no_control(self):
        root = Path(__file__).resolve().parents[1]
        popen = subprocess.Popen

        def launch(command, **kwargs):
            command = list(command)
            self.assertIn('g1-readonly', command)
            index = command.index('-m')
            self.assertEqual(command[index+1], 'gpt_g1')
            command[index:index+2] = ['-c', 'from test_g1_measure import serve_synthetic_camera; serve_synthetic_camera()']
            kwargs['env']['PYTHONPATH'] += ':' + str(root/'tests')
            return popen(command, **kwargs)

        with tempfile.TemporaryDirectory() as directory, patch('subprocess.Popen', launch):
            with ServiceClient(root, directory, python=sys.executable, backend='g1-readonly', rgbd=True) as client:
                self.assertFalse(client.ready['can_command'])
                view = client.call('get_rgbd_view', {
                    'camera': 'head', 'queries': [{'label': 'item', 'rgb': [189, 42, 21]}], 'compare': True,
                    'support_box_px': [40, 50, 990, 700]})
                self.assertEqual(view['base_link_preview'], {
                    'available': False, 'reason': 'unverified_camera_to_robot', 'for_motion': False})
                plane = view['support_plane']
                self.assertTrue(plane['available'], plane)
                self.assertFalse(plane['for_motion'])
                self.assertAlmostEqual(plane['surfaces'][0]['signed_distance_m'], .45, delta=.002)
                item = view['matches'][0]['candidates'][0]
                self.assertEqual(item['box_px'], [305, 250, 395, 300])
                width, height = view['size_px']
                mask = np.zeros((height, width), dtype=bool)
                mask[250:300, 305:395] = True
                bits = base64.b64encode(np.packbits(mask, bitorder='little').tobytes()).decode('ascii')
                measured = client.call('measure_masks', {
                    'frame_id': view['frame_id'], 'masks': [{'label': 'item', 'size_px': [width, height],
                                                            'bits_base64': bits}]})
                self.assertEqual(measured['matches'][0]['candidates'][0]['surface_median_m'], item['surface_median_m'])
                refreshed = client.call('refine_object', {'frame_id': view['frame_id'],
                                                         'candidate_ids': [item['candidate_id']]})
                self.assertFalse(refreshed['for_motion'] or refreshed['identity_verified'])
                self.assertEqual(refreshed['matches'][0]['candidates'][0]['box_px'], [310, 250, 400, 300])
                with self.assertRaises(AgentError) as denied:
                    client.call('start_skill', {'plan_id': 'missing', 'request_id': 'readonly'})
                self.assertEqual(denied.exception.code, 'read_only')
                status = client.call('geometry_status')['transport']
                self.assertEqual(status['commands_sent'], 0)
                self.assertEqual(status['command_publishers_created'], 0)
            self.assertEqual(client.process.returncode, 0)


class MeasurementTests(unittest.TestCase):
    def test_dense_surface_subsampling_preserves_center_on_even_rectangles(self):
        from gpt_g1.g1_measure import measure_surface
        from gpt_g1.mock_vision import CAMERA
        depth = np.full((CAMERA.height, CAMERA.width), 850, dtype=np.uint16)
        for width, height in ((120, 106), (128, 128), (320, 260), (640, 448)):
            left, top = (CAMERA.width-width)//2, (CAMERA.height-height)//2
            with self.subTest(shape=(height, width)):
                region = dict(label="patch", box_px=[left, top, left+width, top+height])
                result = measure_surface(depth, CAMERA, region)
                expected = [-.5*.85/600, -.5*.85/600, .85]
                self.assertEqual(result["support_pixels"], width*height)
                np.testing.assert_allclose(result["surface_median_m"], expected, atol=1e-6)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        self.profile = directory/'head.json'
        geometry = dict(width=20, height=10, matrix=[[100,0,5],[0,100,5],[0,0,1]],
                        distortion=[], distortion_model='none', base_from_camera=np.eye(4).tolist(),
                        depth_scale_m=.001, calibration_id='fixture', rgb_depth_registered=True)
        self.profile.write_text(json.dumps(dict(camera_geometry=geometry, stream_contract_verified=True,
            device_binding=dict(camera='head', sensor_serial='1234'),
            verification=dict(depth_scale='fixture', rgb_depth_registration='fixture'))))
        reference = dict(profile=str(self.profile), sha256=hashlib.sha256(self.profile.read_bytes()).hexdigest())
        facts = configured_stream_geometry(dict(camera_topics={'head': '/camera/head_color'},
                                                rgbd_stream_geometry={'head': reference}))
        common = dict(width=20, height=10, received_monotonic_s=10., packet_identity=(7, 1010, 1000),
                      source_timestamp_raw=1000, encoding='UNCOMPRESSED')
        self.colors = np.zeros((10, 20, 3), dtype=np.uint8)
        self.colors[:5, :6] = [190, 35, 22]
        self.colors[5:, 12:] = [12, 150, 65]
        self.color = dict(common, color_format='RGB', payload=self.colors.tobytes())
        raw = np.full((10, 20), 1000, dtype='<u2')
        raw[:, 10:] = 500
        raw[1, 1] = 0
        self.depth = dict(common, color_format='RS2_FORMAT_Z16', payload=raw.tobytes())
        self.now = 10.1
        self.transport = SimpleNamespace(rgbd_stream_geometry=facts,
            camera_frame_history=lambda: {'head': [self.color], 'head_depth': [self.depth]})
        backend = G1Backend(SimpleNamespace(clock=lambda: self.now), self.transport, SimpleNamespace(model_id='test'))
        self.tools = AgentTools(SimpleNamespace(_g1=True, _native=True, backend=backend, data_dir=directory))

    def view(self):
        return self.tools.dispatch('get_rgbd_view', {'camera': 'head'})

    def measure(self, frame, boxes):
        return self.tools.dispatch('measure_rgbd', {'frame_id': frame,
            'regions': [{'label': 'item', 'box_px': box} for box in boxes]})

    def find(self, frame, *queries):
        return self.tools.dispatch('find_object', {'frame_id': frame, 'queries': list(queries)})

    def bind_pose(self, *, fixed=True, model_id='test', evidence='fixture', mount=None):
        profile = json.loads(self.profile.read_text())
        profile['camera_geometry'].update(
            validated_for_device=True, base_from_camera=[[0, -1, 0, .1], [1, 0, 0, .2], [0, 0, 1, .3], [0, 0, 0, 1]])
        profile['device_binding']['urdf_sha256'] = model_id
        profile['verification']['camera_to_robot'] = evidence
        profile['fixed_external_camera'] = fixed
        if mount:
            profile.update(mount_link=mount, link_from_camera=np.eye(4).tolist())
        self.profile.write_text(json.dumps(profile))
        reference = dict(profile=str(self.profile), sha256=hashlib.sha256(self.profile.read_bytes()).hexdigest())
        self.transport.rgbd_stream_geometry = configured_stream_geometry(dict(
            camera_topics={'head': '/camera/head_color'}, rgbd_stream_geometry={'head': reference}))

    def test_visible_surface_distances_use_one_plane_and_distinct_masks(self):
        raw = np.full((10, 20), 1000, dtype='<u2')
        raw[3:8, 3:7] = 982
        raw[3:8, 12:16] = 1007
        self.depth['payload'] = raw.tobytes()
        frame = self.view()['result']['frame_id']
        regions = [{'label': 'first', 'box_px': [3, 3, 7, 8]}, {'label': 'second', 'box_px': [12, 3, 16, 8]}]
        args = {'frame_id': frame, 'regions': regions}
        self.assertNotIn('support_plane', self.tools.dispatch('measure_rgbd', args)['result'])
        args.update(support_box_px=[0, 0, 20, 10], compare=True)
        result = self.tools.dispatch('measure_rgbd', args)['result']
        plane = result['support_plane']
        self.assertTrue(plane['available'], plane)
        self.assertFalse(plane['for_motion'] or result['base_link_preview']['available'])
        self.assertEqual(plane['frame'], 'color_optical')
        self.assertEqual(plane['quality']['samples'], 160)
        self.assertEqual(plane['surfaces'], [{'label': 'first', 'signed_distance_m': .018},
                                            {'label': 'second', 'signed_distance_m': -.007}])
        np.testing.assert_allclose(plane['normal_toward_camera'], [0, 0, -1], atol=1.e-6)
        self.now += .36
        stale = self.tools.dispatch('measure_rgbd', args)['result']
        self.assertEqual(stale['support_plane'], {'available': False, 'reason': 'stale_frame', 'for_motion': False})
        self.assertEqual(stale['comparison']['reason'], 'stale_frame')

    def test_tilted_surface_is_not_an_optical_depth_subtraction(self):
        # Analytic ray intersections with two parallel planes separated by 24 mm.
        v, u = np.mgrid[:10, :20]
        a, b, c = .25, -.14, .91
        denom = 1 - a*(u-5)/100 - b*(v-5)/100
        top = np.zeros((10, 20), bool)
        top[3:8, 8:13] = True
        depth_m = (c - .024*np.sqrt(1+a*a+b*b)*top) / denom
        self.depth['payload'] = np.rint(depth_m*1000).astype('<u2').tobytes()
        self.colors[:] = 0
        self.colors[top] = [200, 10, 20]
        self.color['payload'] = self.colors.tobytes()
        view = self.tools.dispatch('get_rgbd_view', {
            'camera': 'head', 'queries': [{'label': 'surface', 'rgb': [200, 10, 20]}],
            'support_box_px': [0, 0, 20, 10]})['result']
        self.assertNotIn('comparison', view)
        plane = view['support_plane']
        self.assertTrue(plane['available'], plane)
        self.assertAlmostEqual(plane['surfaces'][0]['signed_distance_m'], .024, delta=.001)
        normal = np.array([a, b, -1.])
        np.testing.assert_allclose(plane['normal_toward_camera'], normal/np.linalg.norm(normal), atol=.004)
        measured = self.tools.dispatch('measure_rgbd', {
            'frame_id': view['frame_id'], 'regions': [{'label': 'surface', 'box_px': [8, 3, 13, 8]}],
            'support_box_px': [0, 0, 20, 10]})['result']
        self.assertEqual(measured['support_plane'], plane)

    def test_support_plane_refuses_unreliable_or_unbounded_reference(self):
        box = [0, 0, 20, 10]
        region = {'label': 'top', 'box_px': [14, 3, 19, 8]}
        no_query = self.tools.dispatch('get_rgbd_view', {'camera': 'head', 'support_box_px': box})
        self.assertEqual(no_query['error']['code'], 'invalid_query')
        args = dict(frame_id=self.view()['result']['frame_id'], regions=[region], support_box_px=box)

        def refuse(reason, **override):
            result = self.tools.dispatch('measure_rgbd', {**args, **override})['result']
            self.assertEqual(result['support_plane'], {'available': False, 'reason': reason, 'for_motion': False})

        refuse('insufficient_plane_support')
        refuse('surface_outside_box', support_box_px=[0, 0, 18, 10])
        refuse('overlapping_boxes', regions=[region, dict(region, label='other')])
        refuse('need_all_surfaces', regions=[dict(region, box_px=[0, 0, 2, 2])])
        for invalid in ([0, 0, 21, 10], [True, 0, 20, 10], [0, 0, 0, 0]):
            response = self.tools.dispatch('measure_rgbd', dict(args, support_box_px=invalid))
            self.assertEqual(response['error']['code'], 'invalid_roi')
        for width, reason in ((0, 'insufficient_plane_depth'), (10, 'outside_plane_support')):
            raw = np.zeros((10, 20), dtype='<u2')
            raw[:, :width] = 1000
            raw[3:8, 14:19] = 980
            self.depth['payload'] = raw.tobytes()
            refuse(reason, frame_id=self.view()['result']['frame_id'])

    def test_vertical_order_uses_base_z_not_camera_depth_or_center_pixels(self):
        from gpt_g1.g1_surface import ViewPose
        pose = ViewPose("simulation", np.array([[0,0,1,0],[0,1,0,0],[-1,0,0,.35],[0,0,0,1.]]))

        def order(xs):
            rows = [{"label": str(i), "surface_median_m": [x, 0, .7]} for i, x in enumerate(xs)]
            return pose.preview(rows)["vertical_order"]

        self.assertEqual(order([.02, .10]), dict(axis="base_link.z", min_gap_mm=5,
                                                highest_surface="0", lowest_surface="1"))
        self.assertEqual(order([.10, .02])["highest_surface"], "1")
        for key in ("highest_surface","lowest_surface"):
            self.assertIsNone(order([.02, .02499])[key])
            self.assertIsNotNone(order([.02, .025])[key])
        self.assertIsNone(order([.02, .021, .10])["highest_surface"])
        self.assertEqual(order([.02, .021, .10])["lowest_surface"], "2")

    def test_base_link_preview_transforms_points_but_only_rotates_vectors(self):
        self.bind_pose()
        queries = [{'label': 'a', 'rgb': [190, 35, 22]}, {'label': 'b', 'rgb': [12, 150, 65]}]
        view = self.tools.dispatch('get_rgbd_view', {'camera': 'head', 'queries': queries, 'compare': True})['result']
        preview = view['base_link_preview']
        self.assertTrue(preview['available'])
        self.assertFalse(preview['for_motion'] or view['for_motion'] or view['identity_verified'])
        self.assertEqual((preview['basis'], preview['frame']), ('fixed_camera', 'base_link'))
        self.assertEqual([r['label'] for r in preview['surfaces']], ['a', 'b'])
        np.testing.assert_allclose(preview['delta_xyz_m'], [-.04, .0725, -.5])
        self.assertEqual(preview["vertical_order"]["highest_surface"], "a")
        self.assertEqual(preview["vertical_order"]["lowest_surface"], "b")
        x, y, z = view['matches'][0]['candidates'][0]['surface_median_m']
        np.testing.assert_allclose(preview['surfaces'][0]['point_m'], [.1-y, .2+x, .3+z])
        request = {'frame_id': view['frame_id'], 'queries': queries, 'compare': True}
        self.assertNotIn('base_link_preview', self.find(view['frame_id'], *queries)['result'])
        self.assertEqual(self.tools.dispatch('find_object', request)['result']['base_link_preview'], preview)
        strip = self.tools.dispatch('measure_rgbd', {
            'frame_id': view['frame_id'], 'compare': True,
            'regions': [{'label': 'strip', 'box_px': [0, 3, 10, 6]}]})['result']
        np.testing.assert_allclose(strip['base_link_preview']['surfaces'][0]['long_axis_unit'], [0, 1, 0])
        self.now += .5
        stale = self.tools.dispatch('find_object', request)['result']
        for field in ('base_link_preview', 'comparison', 'relation'):
            self.assertFalse(stale[field]['available'])
            self.assertEqual(stale[field]['reason'], 'stale_frame')
        self.assertNotIn('surfaces', stale['base_link_preview'])
        self.assertNotIn('vertical_order', stale['base_link_preview'])

    def test_mounted_preview_is_frozen_at_capture_and_uses_the_bound_robot_model(self):
        from gpt_g1.g1_feedback import ARM_NAMES, FeedbackCache
        from gpt_g1.g1_kinematics import G1Kinematics
        backend = self.tools.runtime.backend
        kin = G1Kinematics(Path(__file__).resolve().parents[1] / 'assets/g1/model.urdf')
        backend.kinematics = kin
        backend.cache = FeedbackCache(clock=lambda: self.now)
        self.bind_pose(fixed=False, mount='head_link2', model_id=kin.model_id)
        queries = [{'label': 'red', 'point_px': [2, 3]}]
        args = {'camera': 'head', 'queries': queries, 'compare': True}
        missing = self.tools.dispatch('get_rgbd_view', args)['result']
        self.assertEqual(missing['base_link_preview']['reason'], 'stale_feedback')
        self.assertEqual(missing['matches'][0]['status'], 'unique')

        def feed(index, received, yaw):
            records = {'arms': {'name': list(ARM_NAMES), 'position': [0.] * 14},
                       'head': {'name': ['joint_head_yaw', 'joint_head_pitch'],
                                'motor_states': [{'position': yaw}, {'position': 0.}]},
                       'waist': {'name': ['joint_lift_body', 'joint_body_pitch'],
                                 'motor_states': [{'position': 0.}, {'position': 0.}]}}
            for topic, message in records.items():
                backend.cache.ingest(topic, message, source_ns=index, received_s=received)

        feed(1, 9.98, 0.)
        feed(2, 10.01, 0.)
        frame = self.view()['result']['frame_id']
        feed(3, 10.09, .6)
        old = self.tools.dispatch('find_object', {'frame_id': frame, 'queries': queries, 'compare': True})['result']
        pose = old['base_link_preview']
        self.assertEqual(pose['basis'], 'mount_feedback')
        self.assertEqual(pose['receipt_span_s'], .01)
        before = np.r_[old['matches'][0]['candidates'][0]['surface_median_m'], 1.]
        expected = (kin.forward({})['head_link2'] @ before)[:3]
        np.testing.assert_allclose(pose['surfaces'][0]['point_m'], expected, atol=1e-6)
        skewed = self.tools.dispatch('get_rgbd_view', args)['result']
        self.assertEqual(skewed['base_link_preview']['reason'], 'pose_time_mismatch')
        for row in (self.color, self.depth):
            row.update(packet_identity=(8, 1011, 1001), source_timestamp_raw=1001, received_monotonic_s=10.08)
        current = self.tools.dispatch('refine_object', {
            'frame_id': frame, 'candidate_ids': [old['matches'][0]['candidates'][0]['candidate_id']],
            'compare': True})['result']['base_link_preview']
        expected_new = (kin.forward({'idx11_head_joint1': .6})['head_link2'] @ before)[:3]
        np.testing.assert_allclose(current['surfaces'][0]['point_m'], expected_new, atol=1e-6)
        self.assertGreater(np.linalg.norm(expected_new - expected), .001)

    def test_invalid_pose_or_multiple_matches_do_not_yield_actuation_coordinates(self):
        for options, reason in (({'model_id': 'other'}, 'robot_model_mismatch'),
                                ({'evidence': ''}, 'invalid_camera_pose'),
                                ({'fixed': False}, 'camera_pose_unknown'),
                                ({'mount': 'head_link2'}, 'camera_pose_unknown')):
            with self.subTest(options=options):
                self.bind_pose(**options)
                view = self.tools.dispatch('get_rgbd_view', {
                    'camera': 'head', 'queries': [{'label': 'red', 'point_px': [2, 3]}], 'compare': True})['result']
                self.assertFalse(view['base_link_preview']['available'])
                self.assertEqual(view['base_link_preview']['reason'], reason)
                self.assertEqual(view['matches'][0]['status'], 'unique')
        self.bind_pose()
        self.colors[:5, 12:18] = self.colors[0, 0]
        self.color['payload'] = self.colors.tobytes()
        view = self.tools.dispatch('get_rgbd_view', {
            'camera': 'head', 'queries': [{'label': 'red', 'rgb': [190, 35, 22]}], 'compare': True})['result']
        self.assertFalse(view['base_link_preview']['available'])
        self.assertEqual(view['base_link_preview']['reason'], 'need_all_surfaces')

    def test_role_queries_with_optical_relation_and_frozen_rgb(self):
        frame = self.view()['result']['frame_id']
        self.color['payload'] = bytes(600)
        source = {'label': 'source', 'point_px': [2, 3]}
        destination = {'label': 'destination', 'rgb': [10, 150, 60]}
        result = self.find(frame, source, destination)['result']
        self.assertFalse(result['for_motion'] or result['identity_verified'])
        self.assertEqual(result['coordinate_frame'], 'color_optical')
        self.assertEqual([match['status'] for match in result['matches']], ['unique', 'unique'])
        first, second = [match['candidates'][0] for match in result['matches']]
        self.assertEqual(first['box_px'], [0, 0, 6, 5])
        self.assertEqual(first['support_pixels'], 29)
        self.assertEqual(first['color_hint'], 'red')
        self.assertEqual(second['color_hint'], 'green')
        self.assertEqual(second['box_px'], [12, 5, 20, 10])
        np.testing.assert_allclose(result['relation']['delta_xyz_m'], [.0725, .04, -.5])
        self.assertEqual(self.find(frame, source, {**source, 'label': 'also'})['result']['relation'],
                         {'available': False, 'reason': 'overlapping_boxes'})

    def test_two_roles_in_one_capture_equal_a_second_query_on_that_frame(self):
        queries = [{'label': 'source', 'rgb': [190, 35, 22]}, {'label': 'target', 'rgb': [12, 150, 65]}]
        args = {'camera': 'head', 'queries': queries}
        result = self.tools.dispatch('get_rgbd_view', args)['result']
        self.depth['payload'] = bytes(400)
        second = self.find(result['frame_id'], *queries)['result']
        self.assertEqual(result['relation'], second['relation'])
        self.assertTrue(result['relation']['available'])
        self.assertFalse(result['identity_verified'] or result['for_motion'])
        self.assertEqual(result['matches'][0]['candidates'][0]['box_px'], [0, 0, 6, 5])
        self.assertEqual(len(self.tools.measurements.frames), 1)
        self.assertFalse(self.tools.dispatch('get_rgbd_view', dict(args, queries=[]))['ok'])
        self.assertEqual(len(self.tools.measurements.frames), 1)

    def test_principal_spans_rotate_with_shape_and_square_has_no_long_axis(self):
        from gpt_g1.g1_surface import principal_axes, principal_spans

        horizontal, vertical = np.meshgrid(np.linspace(-.06, .06, 81), np.linspace(-.01, .01, 21))
        points = np.c_[horizontal.ravel(), vertical.ravel(), np.full(horizontal.size, .7)]
        center, axes = principal_axes(points)
        spans = principal_spans(points, center, axes)
        angle = np.pi/4
        rotation = np.array([[np.cos(angle), -np.sin(angle), 0],
                             [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
        moved = points@rotation.T + [.2, .1, .1]
        center, axes = principal_axes(moved)
        np.testing.assert_allclose(principal_spans(moved, center, axes), spans, atol=1e-8)
        self.assertAlmostEqual(abs(axes[0]@rotation[:, 0]), 1.)
        frame = self.view()['result']['frame_id']
        square, strip = self.measure(frame, [[10, 0, 20, 10], [0, 3, 10, 6]])['result']['regions']
        self.assertIsNone(square['long_axis_unit'])
        np.testing.assert_allclose(strip['long_axis_unit'], [1., 0., 0.], atol=1e-6)
        self.assertGreater(strip['principal_span_p90_m'][0], strip['principal_span_p90_m'][1])

    def test_opt_in_comparison_uses_one_valid_frame_and_drops_stale_answers(self):
        queries = [{'label': 'a', 'rgb': [190, 35, 22]}, {'label': 'b', 'rgb': [12, 150, 65]}]
        args = {'camera': 'head', 'queries': queries, 'compare': True}
        view = self.tools.dispatch('get_rgbd_view', args)['result']
        ranking = view['comparison']
        self.assertEqual(ranking['leftmost'], 'a')
        self.assertEqual(ranking['widest'], 'a')
        self.assertEqual(ranking['nearest_to_camera'], 'b')
        self.assertFalse(view['for_motion'] or view['identity_verified'])
        req = {'frame_id': view['frame_id'], 'queries': queries, 'compare': True}
        self.assertEqual(self.tools.dispatch('find_object', req)['result']['comparison'], ranking)
        self.assertNotIn('comparison', self.find(view['frame_id'], *queries)['result'])
        for row in (self.color, self.depth):
            row.update(packet_identity=(8, 1011, 1001), source_timestamp_raw=1001, received_monotonic_s=10.05)
        updated = self.tools.dispatch('refine_object', {
            'frame_id': view['frame_id'], 'compare': True,
            'candidate_ids': [m['candidates'][0]['candidate_id'] for m in view['matches']]})['result']
        self.assertNotEqual(view['frame_id'], updated['frame_id'])
        self.assertEqual(updated['comparison'], ranking)
        self.assertFalse(self.tools.dispatch('get_rgbd_view', {'camera': 'head', 'compare': True})['ok'])
        self.assertFalse(self.tools.dispatch('find_object', dict(req, compare=1))['ok'])
        self.now += .5
        stale = self.tools.dispatch('find_object', req)['result']
        self.assertEqual(stale['comparison'], {'available': False, 'reason': 'stale_frame'})
        self.assertTrue(stale['stale'])

    def test_ambiguous_color_and_empty_query_do_not_produce_relation(self):
        self.colors[:5, 12:18] = self.colors[0, 0]
        self.color['payload'] = self.colors.tobytes()
        frame = self.view()['result']['frame_id']
        query = {'label': 'a', 'rgb': [190, 35, 22]}
        reply = self.find(frame, query, {'label': 'b', 'rgb': [45, 90, 255]})['result']
        self.assertEqual([match['status'] for match in reply['matches']], ['ambiguous', 'not_found'])
        self.assertFalse(reply['relation']['available'])
        compared = self.tools.dispatch('find_object', {'frame_id': frame, 'compare': True,
            'queries': [query, {'label': 'b', 'rgb': [12, 150, 65]}]})['result']
        self.assertEqual(compared['comparison'], {'available': False, 'reason': 'need_all_surfaces'})
        narrowed = self.find(frame, dict(query, box_px=[10, 0, 20, 5]))['result']
        self.assertEqual(narrowed['matches'][0]['status'], 'unique')

    def test_refine_requires_advancing_pair_and_uses_new_depth(self):
        initial = self.view()['result']['frame_id']
        match = self.find(initial, {'label': 'item', 'point_px': [2, 3]})['result']['matches'][0]
        query = {'label': 'item', 'reference_id': match['candidates'][0]['candidate_id']}
        request = {'frame_id': initial, 'candidate_ids': [query['reference_id']]}
        self.assertEqual(self.tools.dispatch('refine_object', request)['error']['code'], 'nonadvancing_frame')
        duplicate = self.view()['result']['frame_id']
        self.assertEqual(self.find(duplicate, query)['error']['code'], 'nonadvancing_frame')
        self.colors[:5, :6] = 0
        self.colors[:5, 12:18] = [185, 30, 25]
        self.color['payload'] = self.colors.tobytes()
        for row in (self.color, self.depth):
            row.update(packet_identity=(8, 1011, 1001), source_timestamp_raw=1001, received_monotonic_s=10.05)
        advanced = self.view()['result']['frame_id']
        reply = self.find(advanced, query)['result']
        self.assertEqual(reply['matches'][0]['status'], 'review')
        self.assertEqual(reply['matches'][0]['reason'], 'moved_or_replaced')
        candidate = reply['matches'][0]['candidates'][0]
        self.assertNotIn('candidate_id', candidate)
        self.assertEqual(candidate['box_px'], [12, 0, 18, 5])
        self.assertEqual(candidate['surface_median_m'][2], .5)
        self.assertFalse(reply['identity_verified'])
        refreshed = self.tools.dispatch('refine_object', request)['result']
        self.assertNotEqual(refreshed['frame_id'], initial)
        self.assertTrue(Path(refreshed['view_artifact']).is_file())
        self.assertEqual(refreshed['matches'][0]['candidates'][0]['box_px'], [12, 0, 18, 5])
        self.assertEqual(refreshed['previous_frame_id'], initial)
        self.assertEqual(self.tools.dispatch('refine_object', dict(request, frame_id=advanced))['error']['code'],
                         'unknown_candidate')
        self.assertEqual(self.find(advanced, dict(query, reference_id='missing'))['error']['code'], 'unknown_candidate')

    def test_refine_rejects_size_change_and_can_use_oldest_cached_reference(self):
        initial = self.view()['result']['frame_id']
        first = self.find(initial, {'label': 'part', 'point_px': [3, 3]})['result']['matches'][0]
        request = {'frame_id': initial, 'candidate_ids': [first['candidates'][0]['candidate_id']]}
        for _ in range(5):
            self.view()
        self.colors[:, :10] = [190, 35, 22]
        self.color['payload'] = self.colors.tobytes()
        self.depth['payload'] = np.full((10, 20), 1600, dtype='<u2').tobytes()
        for row in (self.color, self.depth):
            row.update(packet_identity=(8, 1011, 1001), source_timestamp_raw=1001, received_monotonic_s=10.05)
        match = self.tools.dispatch('refine_object', request)['result']['matches'][0]
        self.assertEqual(match['status'], 'inconsistent')
        self.assertGreater(match['span_ratio'], 2)
        self.assertNotIn('candidate_id', match['candidates'][0])
        self.assertEqual(self.tools.dispatch('refine_object', request)['error']['code'], 'unknown_frame')

    def test_missing_depth_mixed_depth_and_invalid_inputs(self):
        raw = np.zeros((10, 20), dtype='<u2')
        raw[5:, 12:16] = 450
        raw[5:, 16:] = 650
        self.depth['payload'] = raw.tobytes()
        frame = self.view()['result']['frame_id']
        query = {'label': 'item', 'point_px': [3, 3]}
        self.now += 2
        result = self.find(frame, {'label': 'item', 'rgb': [190, 35, 22]},
                           {'label': 'dest', 'rgb': [12, 150, 65]})['result']
        self.assertTrue(result['stale'])
        self.assertFalse(result['relation']['available'])
        self.assertEqual([match['candidates'][0]['reason'] for match in result['matches']],
                         ['insufficient_depth', 'mixed_depth'])
        selected = self.find(frame, query)['result']['matches'][0]
        self.assertEqual(selected['candidates'][0]['reason'], 'invalid_seed_depth')
        for args in ([], [query, query], [query]*5, [dict(query, rgb=[12, 15, 16])],
                     [dict(query, point_px=[True, 3])], [dict(query, tolerance=81)],
                     [dict(query, box_px=[5, 5, 10, 10])], [{'label': 'x', 'rgb': [256, 0, 0]}]):
            self.assertFalse(self.find(frame, *args)['ok'])

    def test_seed_depth_separates_identical_colors_from_table(self):
        self.color['payload'] = bytes(600)
        raw = np.full((10, 20), 890, dtype='<u2')
        raw[1:7, 4:9] = 800
        self.depth['payload'] = raw.tobytes()
        frame = self.view()['result']['frame_id']
        result = self.find(frame, {'label': 'selected', 'point_px': [5, 5]},
                           {'label': 'background', 'rgb': [0, 0, 0]})['result']
        selected, background = result['matches']
        self.assertEqual(selected['candidates'][0]['box_px'], [4, 1, 9, 7])
        self.assertEqual(selected['candidates'][0]['surface_median_m'][2], .8)
        self.assertEqual(background['status'], 'unbounded')
        self.assertFalse(result['relation']['available'])

    def test_native_mask_transport_is_shape_bound_and_rejects_invalid_payloads(self):
        self.bind_pose()
        frame = self.view()['result']['frame_id']

        def encode(label, mask):
            packed = np.packbits(mask, bitorder='little').tobytes()
            return {'label': label, 'size_px': [20, 10], 'bits_base64': base64.b64encode(packed).decode()}

        def measure(*masks):
            return self.tools.dispatch('measure_masks', {'frame_id': frame, 'masks': list(masks)})

        source = encode('source', self.colors[:, :, 0] > 150)
        target = encode('target', self.colors[:, :, 1] > 100)
        result = measure(source, target)['result']
        self.assertEqual(result['basis'], 'supplied_masks')
        self.assertFalse(result['identity_verified'] or result['for_motion'])
        self.assertEqual(result['matches'][0]['candidates'][0]['support_pixels'], 29)
        self.assertEqual(result['relation']['delta_xyz_m'][2], -.5)
        compared = self.tools.dispatch('measure_masks', {'frame_id': frame, 'compare': True,
                                                        'masks': [source, target]})['result']
        self.assertEqual(compared['comparison']['nearest_to_camera'], 'target')
        np.testing.assert_allclose(compared['base_link_preview']['delta_xyz_m'], [-.04, .0725, -.5])
        self.assertFalse(compared['for_motion'])
        for change in ({'size_px': [10, 20]}, {'bits_base64': '!'*36}, {'bits_base64': 'AAAA'},
                       {'bits_base64': 'A'*36}, {'bits_base64': None}, {'path': 'not_used'}):
            with self.subTest(change=change):
                self.assertFalse(measure(dict(source, **change))['ok'])
        self.assertFalse(measure(source, source)['ok'])
        self.assertFalse(measure()['ok'])

    def test_mixed_mask_does_not_get_a_misleading_median_color(self):
        self.colors[:5, :3] = [25, 45, 225]
        self.color['payload'] = self.colors.tobytes()
        frame = self.view()['result']['frame_id']
        mask = np.zeros((10, 20), dtype=np.uint8)
        mask[:5, :6] = 1
        packed = np.packbits(mask, bitorder='little').tobytes()
        reply = self.tools.dispatch('measure_masks', {'frame_id': frame, 'masks': [
            {'label': 'patch', 'size_px': [20, 10], 'bits_base64': base64.b64encode(packed).decode()}]})
        self.assertIsNone(reply['result']['matches'][0]['candidates'][0]['color_hint'])

    def test_snapshot_batch_and_partial_failure(self):
        view = self.view()['result']
        self.assertFalse(view['stale'] or view['for_motion'])
        self.assertEqual(view['receipt_age_s'], .1)
        self.assertTrue(Path(view['view_artifact']).is_file())
        self.depth['payload'] = bytes(400)
        reply = self.measure(view['frame_id'], [[0,0,12,10], [10,0,20,10], [0,0,3,3], [True,0,8,8]])['result']
        first, second, hole, bad = reply['regions']
        self.assertEqual(first['support_pixels'], 99)
        np.testing.assert_allclose(first['surface_median_m'], [0,0,1])
        self.assertEqual(second['surface_median_m'][2], .5)
        self.assertEqual(hole['error']['code'], 'invalid_depth')
        self.assertEqual(bad['error']['code'], 'invalid_roi')
        self.assertFalse(reply['for_motion'] or reply['stale'])
        self.now += 1
        self.assertTrue(self.measure(view['frame_id'], [[0,0,10,10]])['result']['stale'])
        self.assertEqual(self.view()['error']['code'], 'missing_rgbd')

    def test_rejects_unbound_frames_and_profiles(self):
        frame = self.view()['result']['frame_id']
        for _ in range(6):
            self.view()
        self.assertEqual(self.measure(frame, [[0,0,10,10]])['error']['code'], 'unknown_frame')
        current = self.view()['result']['frame_id']
        self.assertFalse(self.measure(current, [[0,0,10,10]]*9)['ok'])
        self.profile.write_text('{}')
        self.assertEqual(self.view()['error']['code'], 'calibration_mismatch')
        self.transport.rgbd_stream_geometry.clear()
        self.assertEqual(self.view()['error']['code'], 'unverified_stream')

    def test_project_profiles(self):
        config = json.loads((Path(__file__).resolve().parents[1]/'config/robot.json').read_text(encoding='utf8'))
        self.assertEqual(set(configured_stream_geometry(config)), {'head', 'hand_left', 'hand_right'})

    def test_stream_must_retain_bound_camera_and_verified_scale(self):
        facts = self.transport.rgbd_stream_geometry['head']
        for key in ('rgb_depth_registered', 'depth_scale_verified'):
            facts[key] = False
            self.assertEqual(self.view()['error']['code'], 'unverified_stream')
            facts[key] = True
        facts['depth_scale_m'] = .01
        self.assertEqual(self.view()['error']['code'], 'calibration_mismatch')
        facts['depth_scale_m'] = .001
        facts['sensor_serial'] = '5678'
        self.assertEqual(self.view()['error']['code'], 'calibration_mismatch')
        facts['sensor_serial'] = '1234'
        profile = json.loads(self.profile.read_text())
        profile['device_binding']['camera'] = 'hand_left'
        self.profile.write_text(json.dumps(profile))
        facts['profile_sha256'] = hashlib.sha256(self.profile.read_bytes()).hexdigest()
        self.assertEqual(self.view()['error']['code'], 'calibration_mismatch')
