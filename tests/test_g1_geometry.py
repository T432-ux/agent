from dataclasses import replace
import unittest

import numpy as np
from scipy.spatial.transform import Rotation

from gpt_g1.agent_contracts import AgentError
from gpt_g1.g1_collision import CollisionChecker, search_joint_path
from gpt_g1.g1_feedback import EvidenceStore
from gpt_g1.g1_kinematics import G1Kinematics
from gpt_g1.g1_perception import CameraGeometry, ObjectTrack, ResultDetectors, localize_mask, rigid_calibration, pivot_tcp_calibration
from gpt_g1.g1_perception_worker import color_mask
from test_g1_backend import recorded_state, ROOT


class GeometryTests(unittest.TestCase):
    def test_rigid_calibration_uses_heldout_points_without_claiming_hardware_validation(self):
        rng = np.random.default_rng(2)
        source = rng.uniform(-.2, .2, (12, 3))
        rotation = Rotation.from_euler("xyz", [.1, -.3, .2]).as_matrix()
        target = source @ rotation.T + [.2, -.3, .5]
        result = rigid_calibration(source[:8], target[:8], heldout_source=source[8:], heldout_target=target[8:])
        self.assertLess(result["heldout_rmse_m"], 1e-12)
        self.assertFalse(result["hardware_verified"])
        with self.assertRaises(AgentError):
            rigid_calibration([[i, 0, 0] for i in range(4)], [[i, 0, 0] for i in range(4)])

    def test_pivot_tcp_translation_and_degenerate_poses(self):
        tcp, pivot = np.array([.02, .04, .15]), np.array([.3, .2, .8])
        poses = []
        for rotation in Rotation.random(12, random_state=2).as_matrix():
            pose = np.eye(4); pose[:3, :3] = rotation; pose[:3, 3] = pivot-rotation @ tcp
            poses.append(pose)
        result = pivot_tcp_calibration(poses)
        np.testing.assert_allclose(result["tcp_translation_in_link_m"], tcp, atol=1e-12)
        self.assertEqual(result["tcp_orientation"], "not_estimated_by_pivot_method")
        with self.assertRaises(AgentError): pivot_tcp_calibration([np.eye(4)]*8)

    def camera(self):
        return CameraGeometry(20, 20, ((100, 0, 10), (0, 100, 10), (0, 0, 1)), (),
                              tuple(map(tuple, np.eye(4))), .001, "test_calib", rgb_depth_registered=True)

    def test_rgbd_depth_units_and_transform_are_explicit(self):
        depth, mask = np.full((20, 20), 800, np.uint16), np.ones((20, 20), bool)
        result = localize_mask(depth, mask, self.camera(), rgb_time_s=10, depth_time_s=10.02, now_s=10.1)
        self.assertAlmostEqual(result["center_m"][2], .8)
        self.assertFalse(result["hardware_geometry_verified"])
        for camera in (replace(self.camera(), rgb_depth_registered=False), replace(self.camera(), depth_scale_m=float("nan"))):
            with self.assertRaises(AgentError): localize_mask(depth, mask, camera, rgb_time_s=10, depth_time_s=10, now_s=10)
        with self.assertRaises(AgentError): localize_mask(depth, mask, self.camera(), rgb_time_s=9, depth_time_s=10, now_s=10)

    def test_color_detector_rejects_two_matches(self):
        rgb = np.zeros((40, 60, 3), np.uint8)
        rgb[2:15, 2:15] = [0, 255, 0]
        profile = {"hsv_low": [35, 50, 35], "hsv_high": [90, 255, 255]}
        self.assertEqual(int(color_mask(rgb, profile).sum()), 169)
        rgb[20:35, 35:50] = [0, 255, 0]
        with self.assertRaises(AgentError): color_mask(rgb, profile)

    def test_recorded_g1_fk_and_ik_round_trip_with_explicit_tcp(self):
        kin = G1Kinematics(ROOT / "assets/g1/model.urdf")
        state = kin.positions_from_state(recorded_state())
        tcp = np.eye(4); tcp[:3, 3] = [.02, 0, .08]
        for side in ("left", "right"):
            goal = kin.tcp(state, side, tcp)
            seed = [state[n] for n in kin.names[side]]
            q = kin.inverse(goal, state, side, tcp, seed=np.asarray(seed)+.001)
            actual = kin.tcp(dict(state, **dict(zip(kin.names[side], q))), side, tcp)
            np.testing.assert_allclose(actual, goal, atol=1e-3)
            self.assertGreater(np.linalg.norm(goal[:3, 3]-kin.tcp(state, side, np.eye(4))[:3, 3]), .05)

    def test_full_urdf_collision_bounds_and_missing_scene_do_not_certify_execution(self):
        kin = G1Kinematics(ROOT / "assets/g1/model.urdf")
        checker = CollisionChecker(kin, ROOT / "assets/g1/model.srdf")
        report = checker.check(kin.positions_from_state(recorded_state()))
        self.assertEqual(len(checker.shapes), 59)
        self.assertFalse(report["scene_complete"])
        self.assertFalse(report["hardware_verified"])
        self.assertTrue(report["conservative_bounds"])

    def test_bounded_path_search_checks_edges_not_only_endpoints(self):
        def free(a, b):
            for p in np.linspace(a, b, 30):
                if np.linalg.norm(p) < .25: return False
            return True
        path = search_joint_path([-1, 0], [1, 0], [-1.5, -1.5], [1.5, 1.5], free, iterations=500, seed=1)
        self.assertGreater(len(path), 2)
        self.assertTrue(all(free(a, b) for a, b in zip(path, path[1:])))


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.
        self.store = EvidenceStore(lambda: self.now)
        self.detectors = ResultDetectors(self.store)

    def track(self, z, tcp_z, *, closed=True, x=0., time_step=.1):
        self.now += time_step
        center = np.array([x, 0, z]); extent = np.array([.02, .02, .02])
        track = ObjectTrack("bread", tuple(center), tuple(map(tuple, [center-extent/2, center+extent/2])),
                            (x, 0, tcp_z), closed, self.now, round(self.now*1000), "calib", "synthetic_camera")
        self.detectors.add_track(track)

    def test_closure_without_lift_or_following_does_not_prove_grasp(self):
        for _ in range(4): self.track(.3, .3)
        self.assertFalse(self.detectors.grasp("bread"))
        with self.assertRaises(AgentError): self.store.require("grasp", "bread", None, "calib")

    def test_grasp_persists_only_with_fresh_consistent_visual_tracks(self):
        for z in (.3, .315, .33): self.track(z, z+.02)
        self.assertTrue(self.detectors.grasp("bread"))
        for _ in range(15):
            self.track(.33, .35)
            self.assertTrue(self.detectors.grasp("bread"))
        self.track(.30, .45)
        self.assertFalse(self.detectors.grasp("bread"))
        self.now += 1
        with self.assertRaises(AgentError): self.store.require("grasp", "bread", None, "calib")

    def test_placement_needs_inside_stable_open_and_withdrawn(self):
        box = [[-.1, -.1, .2], [.1, .1, .5]]
        for _ in range(7): self.track(.3, .3, closed=False)
        self.assertFalse(self.detectors.placement("bread", "box", box))
        for _ in range(7): self.track(.3, .5, closed=False)
        self.assertTrue(self.detectors.placement("bread", "box", box))
        self.store.require("placement", "bread", "box", "calib")
        with self.assertRaises(AgentError): self.store.require("supported", "bread", "box", "calib")
        for _ in range(7): self.track(.3, .5, closed=False, x=.2)
        self.assertFalse(self.detectors.placement("bread", "box", box))

    def test_support_requires_calibrated_fresh_force_not_geometric_proximity(self):
        arguments = dict(object_id="bread", target_id="box", force_n=[0, 0, 5], baseline_n=[0, 0, 1],
                         support_axis=[0, 0, 1], threshold_n=2, force_calibration_id="force1",
                         geometry_calibration_id="calib", measured_s=self.now)
        self.assertTrue(self.detectors.support_from_force(**arguments))
        for changes in ({"force_calibration_id": ""}, {"measured_s": self.now-1}, {"threshold_n": float("nan")}):
            with self.assertRaises(AgentError): self.detectors.support_from_force(**dict(arguments, **changes))


if __name__ == "__main__": unittest.main()
