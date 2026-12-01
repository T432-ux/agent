"""Complete geometry compiler and detector-driven executor on synthetic dynamics."""
import copy
import tempfile
import unittest
import xml.etree.ElementTree as ET

import numpy as np

from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_memory import MemoryStore, evaluate_episodes
from gpt_g1.agent_runtime import AgentRuntime
from gpt_g1.g1_backend import G1Backend
from gpt_g1.g1_kinematics import G1Kinematics
from gpt_g1.g1_manipulation import SceneGeometry
from gpt_g1.g1_perception import ObjectTrack, ResultDetectors
from gpt_g1.g1_perception_worker import PerceptionWorker
from test_g1_backend import FakeG1, ROOT, run_to_end


class CartesianFixture(G1Kinematics):
    """Seven-DOF layout with three synthetic Cartesian coordinates, not G1 IK."""
    def __init__(self):
        super().__init__(ROOT / "assets/g1/model.urdf")
        self.model_id = "synthetic_cartesian_fixture"
        self.root = ET.fromstring('<robot><link name="base_link"/><link name="arm_left_link7"><collision><geometry><sphere radius="0.004"/></geometry></collision></link></robot>')
        self.joints = []

    def limits(self, side):
        return ((-4.,)*7, (4.,)*7)

    def forward(self, positions):
        output = {"base_link": np.eye(4)}
        for side in ("left", "right"):
            pose = np.eye(4); pose[:3, 3] = [positions[n] for n in self.names[side][:3]]
            output[f"arm_{side}_link7"] = pose
        return output

    def inverse(self, target, positions, side, link_to_tcp, seed=None):
        result = np.array(seed, float)
        result[:3] = np.asarray(target)[:3, 3]
        return result


def bundle(kin, now, center):
    pose = np.eye(4); pose[:3, 3] = center
    center = np.array(center)
    target = center + [.08, 0, .01]
    return {"schema_version": "g1-geometry-v1",
        "identity": {"urdf_sha256": kin.model_id, "camera_calibration": "cam", "tcp_calibration": "tcp"},
        "link_to_tcp": {"left": np.eye(4).tolist()}, "scene_complete": True, "installed_tool_complete": True,
        "objects": {"bread": {"base_from_object": pose.tolist(), "object_from_tcp": np.eye(4).tolist(),
            "bounds_m": [(center-.01).tolist(), (center+.01).tolist()], "full_extent_measured": True,
            "captured_monotonic_s": now, "frame_sequence": 0}},
        "targets": {"box": {"interior_bounds_m": [(target-[.05, .05, .01]).tolist(), (target+[.05, .05, .09]).tolist()],
            "interior_measured": True, "captured_monotonic_s": now, "frame_sequence": 0}},
        "attached_tool_bounds": [{"link": "arm_left_link7", "link_from_bound": np.eye(4).tolist(), "radius_m": .005}],
        "gripper_profiles": {"left": {"open": {"target_normalized": .5, "expected_raw": [43, 46]},
                                        "close": {"target_normalized": 1., "expected_raw": [119, 121]}}}, "obstacles": []}


class ManipulationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.fake, self.kin = FakeG1(), CartesianFixture()
        self.backend = G1Backend(self.fake.cache, self.fake, self.kin, scope="fake_transport")
        positions = self.kin.positions_from_state(self.fake.cache.snapshot())
        self.center = self.kin.tcp(positions, "left", np.eye(4))[:3, 3]
        self.geometry = SceneGeometry(bundle(self.kin, self.fake.now, self.center), self.kin)
        self.backend.geometry = self.geometry
        self.backend.identity.update(self.geometry.identity)

    def test_complete_compiled_skill_waits_for_independent_results_without_model(self):
        self.run_case(support=True)

    def test_missing_support_blocks_release_and_cannot_be_imported_as_object_success(self):
        self.run_case(support=False)

    def run_case(self, support):
        detectors = ResultDetectors(self.backend.evidence)
        advance = self.fake.advance
        object_center = [self.center.copy()]
        last_closed = [False]
        target_bounds = self.geometry.data["targets"]["box"]["interior_bounds_m"]
        destination = np.mean(target_bounds, axis=0); destination[2] = target_bounds[0][2]+.01
        def observed(seconds):
            advance(seconds)
            q = self.kin.positions_from_state(self.fake.cache.snapshot())
            tcp = self.kin.tcp(q, "left", np.eye(4))[:3, 3]
            closed = self.fake.state["left"]["end_state"][0]["position"] > 119
            if closed:
                object_center[0] = tcp.copy()
            center = object_center[0]
            track = ObjectTrack("bread", tuple(center), tuple(map(tuple, [center-.01, center+.01])),
                                tuple(tcp), bool(closed), self.fake.now, round(self.fake.now*10000), "cam.tcp", "synthetic_rgbd")
            detectors.add_track(track)
            detectors.grasp("bread")
            detectors.placement("bread", "box", target_bounds)
            if support and closed and np.linalg.norm(tcp-destination) < .003:
                detectors.support_from_force("bread", "box", [0, 0, 4], [0, 0, 0], [0, 0, 1], threshold_n=2,
                    force_calibration_id="synthetic_force", geometry_calibration_id="cam.tcp", measured_s=self.fake.now)
            last_closed[0] = closed
        self.fake.advance = observed
        with AgentRuntime(self.directory.name, self.backend) as runtime:
            world = runtime.observe_scene()
            plan = runtime.prepare_manipulation(world["observation_id"], "bread", "box", "left")
            self.assertEqual(len(plan["actions"]), 11)
            self.assertTrue(all(c["blended_path"]["sampled_collision_free"] for c in plan["manipulation"]["collision_checks"]))
            task = run_to_end(runtime, runtime.start_skill(plan["plan_id"], "compiled_task"))
            if support:
                self.assertEqual(task["status"], "completed", task)
                self.assertTrue(task["object_task_success"])
            else:
                self.assertEqual(task["status"], "failed", task)
                self.assertEqual(task["error"]["code"], "evidence_missing")
                commands = [cmd for cmd in self.fake.commands if cmd[0] == "gripper"]
                self.assertEqual(len(commands), 2, commands)
                self.assertFalse(task["task_verified"])
            episode = runtime.export_episode(task["execution_id"])
            candidate = MemoryStore(self.directory.name + "/memory").ingest(episode)
            self.assertFalse(candidate["hardware_execution_ready"])
            report = evaluate_episodes([episode, copy.deepcopy(episode)])
            self.assertEqual(report["unique_episodes"], 1)
            self.assertEqual(report["groups"][0]["validation_scope"], "fake_transport")

    def test_unknown_calibration_or_stale_geometry_blocks_compile(self):
        self.geometry.data["objects"]["bread"]["captured_monotonic_s"] -= 1
        with self.assertRaises(AgentError):
            self.geometry.compile(self.backend.observe(), "bread", "box", "left", self.fake.now)

    def test_native_payload_to_scene_and_detector_pipeline(self):
        import cv2
        center = np.array([0., 0., .8])
        self.geometry = SceneGeometry(bundle(self.kin, self.fake.now-.1, center), self.kin)
        self.backend.geometry = self.geometry
        rgb = np.zeros((20, 20, 3), np.uint8); rgb[:] = [0, 200, 0]
        encoded = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))[1].tobytes()
        depth = np.full((20, 20), 800, "<u2")
        def source():
            common = {"width": 20, "height": 20, "received_monotonic_s": self.fake.now, "frame_count": round(self.fake.now*10000)}
            return {"rgb": dict(common, encoding="PNG", color_format="RGB", payload=encoded),
                    "depth": dict(common, encoding="UNCOMPRESSED", color_format="DEPTH", payload=depth.tobytes())}
        profile = {"rgb_camera": "rgb", "depth_camera": "depth", "depth_dtype": "<u2", "side": "left", "fixed_external_camera": True,
            "camera_geometry": {"width": 20, "height": 20, "matrix": [[100, 0, 10], [0, 100, 10], [0, 0, 1]],
                "distortion": [], "base_from_camera": np.eye(4).tolist(), "depth_scale_m": .001,
                "calibration_id": "cam.tcp", "rgb_depth_registered": True},
            "objects": {"bread": {"hsv_low": [35, 50, 35], "hsv_high": [90, 255, 255],
                "surface_to_center_m": [0, 0, 0], "full_extent_m": [.02, .02, .02]}}}
        worker = PerceptionWorker(self.backend, profile, frame_source=source)
        worker.tick(); worker.tick()
        self.assertEqual(worker.processed_frames, 1)
        self.fake.advance(.1); worker.tick()
        self.assertEqual(worker.processed_frames, 2)
        self.assertAlmostEqual(self.geometry.data["objects"]["bread"]["base_from_object"][2][3], .8)
        with self.assertRaises(AgentError): self.backend.evidence.require("grasp", "bread", None, "cam.tcp")


if __name__ == "__main__": unittest.main()
