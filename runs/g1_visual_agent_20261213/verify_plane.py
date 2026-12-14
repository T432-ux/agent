"""Analytic RGB-D surfaces. Run with the G1 interpreter, without the SDK or model."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

import numpy as np

from gpt_g1.agent_tool import AgentTools
from gpt_g1.g1_backend import G1Backend
from gpt_g1.g1_rgbd import configured_stream_geometry

SEED = 36217
TRIALS = 16
CASES = ("front", "tilted", "noisy", "sparse", "split", "one_sided", "repeated", "stale")


def fixture(folder):
    profile = folder / "camera.json"
    geometry = dict(width=320, height=224, matrix=[[300, 0, 160], [0, 300, 112], [0, 0, 1]],
                    distortion=[], distortion_model="none", base_from_camera=np.eye(4).tolist(),
                    depth_scale_m=.001, calibration_id="plane", rgb_depth_registered=True)
    profile.write_text(json.dumps(dict(camera_geometry=geometry, stream_contract_verified=True,
        device_binding=dict(camera="head", sensor_serial="1234"),
        verification=dict(depth_scale="synthetic", rgb_depth_registration="synthetic"))))
    reference = dict(profile=str(profile), sha256=hashlib.sha256(profile.read_bytes()).hexdigest())
    facts = configured_stream_geometry(dict(camera_topics={"head": "/camera/head_color"},
                                            rgbd_stream_geometry={"head": reference}))
    history = {}
    transport = SimpleNamespace(rgbd_stream_geometry=facts, camera_frame_history=lambda: history)
    clock = SimpleNamespace(now=10.1)
    backend = G1Backend(SimpleNamespace(clock=lambda: clock.now), transport, SimpleNamespace(model_id="fixture"))
    return AgentTools(SimpleNamespace(_g1=True, _native=True, backend=backend, data_dir=folder)), history, clock


def render(index, case, rng):
    # Ray-plane intersections are generated without calling a measured projection function.
    v, u = np.mgrid[:224, :320]
    a = rng.uniform(.18, .31) if case in ("tilted", "noisy") else 0.
    b = rng.uniform(-.08, .08) if a else 0.
    z0 = rng.uniform(.82, 1.03)
    denom = 1 - a*(u-160)/300 - b*(v-112)/300
    normal_length = np.sqrt(1+a*a+b*b)
    plane = z0/denom
    raw = plane.copy()
    colors = np.zeros((224, 320, 3), dtype=np.uint8)
    if case == "split":
        raw[:, :160] += .15
    if case == "sparse":
        raw[rng.random(raw.shape) < .72] = 0
    if case == "one_sided":
        raw[:, 187:] = 0
    if case == "noisy":
        raw += rng.normal(0., .0008, raw.shape)
        raw[rng.random(raw.shape) < .13] = 0
    truth = {}
    queries = []
    for name, x, color, offset in (("low", 81, [176, 39, 41], rng.uniform(.008, .016)),
                                   ("high", 239, [36, 146, 212], rng.uniform(.023, .044))):
        y = rng.integers(84, 140)
        x += rng.integers(-10, 10)
        patch = np.s_[y-12:y+13, x-15:x+16]
        colors[patch] = color
        raw[patch] = (z0-offset*normal_length)/denom[patch]
        if case == "noisy":
            raw[patch] += rng.normal(0., .0008, raw[patch].shape)
        truth[name] = float(offset)
        queries.append(dict(label=name, rgb=color))
    if case == "repeated":
        colors[56:76, 128:148] = queries[0]["rgb"]
    common = dict(width=320, height=224, encoding="UNCOMPRESSED", frame_count=index,
                  received_monotonic_s=10., packet_identity=(index,)*3,
                  source_timestamp_raw=index)
    history = {"head": [dict(common, color_format="RGB", payload=colors.tobytes())],
               "head_depth": [dict(common, color_format="RS2_FORMAT_Z16",
                                   payload=np.rint(raw*1000).astype("<u2").tobytes())]}
    return history, queries, truth


def benchmark(folder):
    tools, live, clock = fixture(folder)
    rng = np.random.default_rng(SEED)
    runs = []
    for case in CASES:
        for trial in range(TRIALS):
            packets, queries, truth = render(len(runs)+1, case, rng)
            live.update(packets)
            clock.now = 10.1
            response = tools.dispatch("get_rgbd_view", dict(camera="head", queries=queries, compare=True,
                                                             support_box_px=[24, 24, 296, 200]))
            if not response["ok"]:
                raise RuntimeError(response["error"])
            view = response["result"]
            if case == "stale":
                regions = [dict(label=role["label"], box_px=role["candidates"][0]["box_px"])
                           for role in view["matches"]]
                clock.now = 10.5
                view = tools.dispatch("measure_rgbd", dict(frame_id=view["frame_id"], regions=regions,
                                      compare=True, support_box_px=[24, 24, 296, 200]))["result"]
            plane = view["support_plane"]
            if plane["for_motion"] or view["for_motion"] or view["base_link_preview"]["available"]:
                raise RuntimeError("Unexpected motion or calibration claim")
            result = dict(case=case, trial=trial, ms=view["tool_ms"], available=plane["available"],
                          reason=plane.get("reason"), expected_m=truth)
            if plane["available"]:
                measured = {r["label"]: r["signed_distance_m"] for r in plane["surfaces"]}
                result["measured_m"] = measured
                result["errors_mm"] = [abs(truth[k]-measured[k])*1000 for k in truth]
                result["nearest"] = view["comparison"]["nearest_to_camera"]
                result["higher"] = max(measured, key=measured.get)
            runs.append(result)
    summary = {}
    for case in CASES:
        rows = [row for row in runs if row["case"] == case]
        ok = [row for row in rows if row["available"]]
        errors = [e for row in ok for e in row["errors_mm"]]
        summary[case] = dict(trials=len(rows), estimated=len(ok), reasons=Counter(row["reason"] for row in rows if not row["available"]),
                             higher_correct=sum(row["higher"] == "high" for row in ok),
                             nearest_is_higher=sum(row["nearest"] == "high" for row in ok),
                             max_error_mm=max(errors) if errors else None)
    return dict(scope="synthetic_readonly", seed=SEED, model_requests=0, hardware_commands=0,
                cases=summary, runs=runs)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        data = benchmark(Path(work))
    print(json.dumps(data["cases"], indent=2))
    if len(sys.argv) > 1:
        with Path(sys.argv[1]).open("x", encoding="utf8") as out:
            json.dump(data, out, indent=2, allow_nan=False)
            out.write("\n")
