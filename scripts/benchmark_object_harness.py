"""Synthetic RGB-D replay: previous pixel box versus appearance re-query on the same new frame."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace

import numpy as np

from gpt_g1.agent_memory import write_json
from gpt_g1.agent_tool import AgentTools
from gpt_g1.g1_backend import G1Backend
from gpt_g1.g1_perception import CameraGeometry, deproject_depth_pixels
from gpt_g1.g1_rgbd import configured_stream_geometry


ROOT = Path(__file__).resolve().parents[1]
CASES = ("static", "short_translation", "translated", "center_hole", "same_color", "missing_depth",
         "removed", "lookalike", "same_appearance_swap", "low_contrast", "swap_in_place")


class Replay:
    def __init__(self, directory):
        config = json.loads((ROOT/"config/robot.json").read_text(encoding="utf8"))
        facts = configured_stream_geometry(config)
        profile = json.loads(Path(facts["head"]["profile"]).read_text(encoding="utf8"))
        self.camera = CameraGeometry(**profile["camera_geometry"])
        self.stamp = 1000
        self.history = {}
        transport = SimpleNamespace(rgbd_stream_geometry=facts, camera_frame_history=lambda: self.history)
        backend = G1Backend(SimpleNamespace(clock=lambda: self.stamp+.01), transport,
                            SimpleNamespace(model_id="synthetic"), scope="fake_transport")
        self.tools = AgentTools(SimpleNamespace(_g1=True, _native=True, backend=backend, data_dir=directory))

    def call(self, tool, **arguments):
        result = self.tools.dispatch(tool, arguments)
        if not result["ok"]:
            raise ValueError(result["error"])
        return result["result"]

    def publish(self, colors, depth):
        self.stamp += 1
        common = dict(width=self.camera.width, height=self.camera.height,
                      encoding="UNCOMPRESSED", frame_count=self.stamp, received_monotonic_s=self.stamp,
                      packet_identity=(self.stamp, self.stamp, self.stamp), source_timestamp_raw=self.stamp)
        self.history = {
            "head": [dict(common, color_format="RGB", payload=colors.tobytes())],
            "head_depth": [dict(common, color_format="RS2_FORMAT_Z16", payload=depth.tobytes())],
        }

    def trial(self, case, rng):
        camera = self.camera
        center = rng.integers([210, 220], [400, 500])
        radius = rng.integers([28, 18], [70, 52])
        box = np.r_[center-radius, center+radius+1].tolist()
        shifted = center + rng.integers([280, -110], [440, 100])
        rgb = rng.integers([140, 20, 30], [230, 90, 140])
        background = rgb + 5 if case == "low_contrast" else [46, 80, 115]
        raw = int(rng.integers(450, 800))
        depth = np.full((camera.height, camera.width), 1000, dtype="<u2")
        colors = np.empty((*depth.shape, 3), dtype=np.uint8)
        colors[:] = background

        def paint(location, dimensions, value):
            left, top = location-dimensions
            right, bottom = location+dimensions+1
            region = np.s_[top:bottom, left:right]
            colors[region] = rgb + rng.integers(-6, 7, size=colors[region].shape)
            depth[region] = value

        paint(center, radius, raw)
        self.publish(colors, depth)
        view = self.call("get_rgbd_view", camera="head")
        first = self.call("find_object", frame_id=view["frame_id"],
                          queries=[{"label": "source", "point_px": center.tolist()}])["matches"][0]
        if first["status"] != "unique":
            raise RuntimeError("Synthetic initial view must have a visible selected surface")
        colors[:] = background
        depth[:] = 1000
        present = case not in ("removed", "lookalike", "same_appearance_swap", "swap_in_place")
        position = shifted if case in ("translated", "low_contrast") else center
        if case == "short_translation":
            position = center + [int(1.5*radius[0]), 0]
        if present or case == "swap_in_place":
            paint(position, radius, raw if case != "missing_depth" else 0)
        if case == "center_hole":
            depth[center[1]-3:center[1]+4, center[0]-3:center[0]+4] = 0
        if case in ("same_color", "same_appearance_swap", "lookalike"):
            paint(shifted, radius if case != "lookalike" else np.array([8, 7]), raw)
        self.publish(colors, depth)
        started = time.perf_counter()
        refreshed = self.call("refine_object", frame_id=view["frame_id"],
                              candidate_ids=[first["candidates"][0]["candidate_id"]])
        elapsed_ms = (time.perf_counter()-started)*1000
        measurement = self.call("measure_rgbd", frame_id=refreshed["frame_id"],
                                regions=[{"label": "source", "box_px": box}])["regions"][0]
        match = refreshed["matches"][0]
        expected = deproject_depth_pixels([position], [raw*camera.depth_scale_m], camera)[0] if present else None

        def score(surface):
            if surface is None:
                return "abstained"
            if expected is None:
                return "absent_but_returned"
            error_mm = np.linalg.norm(np.subtract(surface, expected))*1000
            return "within_5mm" if error_mm <= 5 else "over_5mm"

        selected = match["candidates"][0]["surface_median_m"] if match["status"] == "unique" else None
        candidate = match["candidates"][0].get("surface_median_m") if match["count"] == 1 else None
        return {"prior_box": score(measurement.get("surface_median_m")), "refine": score(selected),
                "single_candidate": score(candidate), "status": match["status"], "capture_and_refine_ms": elapsed_ms}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=10)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.trials <= 1000:
        parser.error("Use 1..1000 trials per condition")
    rng = np.random.default_rng(args.seed)
    report = {"scope": "synthetic_rgbd_only", "seed": args.seed, "trials_per_case": args.trials,
              "hardware_commands": 0, "model_requests": 0, "cases": {}}
    with tempfile.TemporaryDirectory() as directory:
        replay = Replay(Path(directory))
        for case in CASES:
            results = [replay.trial(case, rng) for _ in range(args.trials)]
            stats = {key: dict(Counter(row[key] for row in results))
                     for key in ("prior_box", "single_candidate", "refine", "status")}
            elapsed = [row["capture_and_refine_ms"] for row in results]
            stats["p50_capture_and_refine_ms"] = round(float(np.median(elapsed)), 2)
            report["cases"][case] = stats
            for artifact in (Path(directory)/"views").glob("view_*.png"):
                artifact.unlink()
    if args.output:
        write_json(args.output, report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
