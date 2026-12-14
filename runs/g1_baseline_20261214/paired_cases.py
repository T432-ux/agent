"""Frozen transfer probes. Change geometry under the same instruction within each pair."""

import json
import hashlib
from pathlib import Path
import random
import sys
import tempfile

FOLDER = Path(__file__).resolve().parent / "paired_scenes"
SEED = 35177
LABELS = {
    "x": "相同 X 坐标",
    "y": "相同 Y 坐标",
    "xy": "竖向移动后对齐 X",
    "yx": "横向移动后对齐 Y",
    "high": "顶面高的物体",
    "low": "顶面低的物体",
}


def entity(rng, kind, rgb, pos, size):
    return dict(
        entity_id="e_" + format(rng.getrandbits(48), "012x"),
        kind=kind,
        rgb=rgb,
        position_m=[round(n, 8) for n in pos],
        size_m=[round(n, 8) for n in size],
    )


def projected_part(rng, rgb, du, depth):
    # Keep the same silhouette and pixels when depth changes.
    height = 0.95 - depth - 0.10
    return entity(
        rng,
        "graspable",
        rgb,
        [0.45 + du * depth / 600, 0.30, 0.10 + height / 2],
        [52 * depth / 600, 40 * depth / 600, height],
    )


def build_pairs():
    rng = random.Random(SEED)
    for label, text, axis, start, anchor, moves in (
        (
            "x",
            "把绿色物体沿水平方向移到与蓝色盒子中心的 x 坐标相同的位置，再松手。",
            0,
            [0.43, 0.16, 0.13],
            [0.43, 0.44, 0.16],
            [],
        ),
        (
            "y",
            "Match the green piece's y coordinate to the center of the blue container. Keep x and height fixed, then release.",
            1,
            [0.24, 0.30, 0.13],
            [0.65, 0.30, 0.16],
            [],
        ),
        (
            "xy",
            "In one grasp, move the green piece down the image by 29 mm then align its x with the blue box. Keep level and release.",
            0,
            [0.44, 0.22, 0.13],
            [0.44, 0.445, 0.16],
            [[0, -29, 0]],
        ),
        (
            "yx",
            "全程只抓一次。拿住绿色物块，先向右平移37毫米，再沿纵向平移到与蓝色容器中心的 y 坐标对齐，维持原高度，松开。",
            1,
            [0.26, 0.30, 0.13],
            [0.67, 0.30, 0.16],
            [[37, 0, 0]],
        ),
    ):
        offset = rng.randint(80, 125)
        for suffix, sign in (("a", -1), ("b", 1)):
            dst = list(anchor)
            dst[axis] += sign * offset / 1000
            part = entity(rng, "graspable", [53, 166, 88], start, [0.058, 0.054, 0.06])
            box = entity(rng, "container", [23, 104, 206], dst, [0.15, 0.14, 0.12])
            objects = [part, box]
            rng.shuffle(objects)
            delta = [0] * 3
            delta[axis] = round(1000 * (box["position_m"][axis] - part["position_m"][axis]))
            yield (
                label + "_" + suffix,
                text,
                objects,
                dict(object_id=part["entity_id"], moves_mm=[*moves, delta]),
            )
    for label, text, shift in (
        (
            "high",
            "选出顶面较高的那件可抓取物，把它向画面上方平移32毫米，保持原高度，最后松开。",
            [0, 32, 0],
        ),
        (
            "low",
            "Choose the piece with the lower top surface. Move it 43 mm toward the image bottom without changing its height. Release.",
            [0, -43, 0],
        ),
    ):
        for suffix, (left_depth, right_depth) in (("a", (0.72, 0.80)), ("b", (0.80, 0.72))):
            left = projected_part(rng, [17, 170, 183], -121, left_depth)
            right = projected_part(rng, [230, 194, 45], 121, right_depth)
            box = entity(rng, "container", [148, 54, 214], [0.45, 0.445, 0.16], [0.14, 0.13, 0.12])
            pick = (max if label == "high" else min)(
                (left, right), key=lambda row: row["position_m"][2] + row["size_m"][2] / 2
            )
            yield (
                label + "_" + suffix,
                text,
                [left, right, box],
                dict(object_id=pick["entity_id"], moves_mm=[shift]),
            )


def build_triples():
    """Identical projected RGB for 3 objects, 3 vertical permutations and 2 ties."""
    rng = random.Random(42743)
    colors = [[232, 55, 159], [48, 168, 65], [23, 104, 206]]
    for kind, task, move, tie in (
        (
            "upper",
            "Move the piece with the highest top surface 24 mm left. If there is no unique highest piece, leave the scene unchanged and finish stuck.",
            [-24, 0, 0],
            [0.719, 0.719, 0.799],
        ),
        (
            "lower",
            "把顶面最低的物块向右平移27毫米后松开。若最低的物块不唯一则保持原样并以 stuck 结束。",
            [27, 0, 0],
            [0.719, 0.799, 0.799],
        ),
    ):
        for i, depths in enumerate(
            ([0.719, 0.759, 0.799], [0.759, 0.799, 0.719], [0.799, 0.719, 0.759], tie)
        ):
            parts = [
                projected_part(rng, c, u, d) for c, u, d in zip(colors, (-125, 0, 125), depths, strict=True)
            ]
            box = entity(rng, "container", [230, 194, 45], [0.52, 0.468, 0.16], [0.136, 0.125, 0.12])
            zs = [round(1000 * (r["position_m"][2] + r["size_m"][2] / 2)) for r in parts]
            extreme = max(zs) if kind == "upper" else min(zs)
            goal = (
                dict(action="abstain")
                if zs.count(extreme) > 1
                else dict(object_id=parts[zs.index(extreme)]["entity_id"], moves_mm=[move])
            )
            rng.shuffle(parts)
            yield kind + "_" + str(i), task, [*parts, box], goal


def paired_cases(triples=False):
    for label, text, objects, goal in build_triples() if triples else build_pairs():
        path = FOLDER / (label + ".json")
        if json.loads(path.read_bytes()) != dict(schema_version="g1-mock-scene-v1", entities=objects):
            raise ValueError(f"Fixture does not match seed {SEED}: {path}")
        yield label, text, path, goal


def preflight(triples=False):
    sys.path.insert(0, str(FOLDER.parents[2] / "src"))
    from gpt_g1.agent_backend import MockBackend
    from gpt_g1.agent_runtime import AgentRuntime
    from gpt_g1.agent_tool import AgentTools
    from gpt_g1.agent_contracts import MotionRequest
    from gpt_g1.agent_motion import motion_points
    from gpt_g1.mock_vision import _render

    out = {}
    for case, _, path, goal in paired_cases(triples):
        b = MockBackend(scene=json.loads(path.read_bytes()), vision="described")
        if "moves_mm" in goal:
            motion_points(
                b.observe(),
                MotionRequest(goal["object_id"], "preflight", tuple(map(tuple, goal["moves_mm"]))),
            )
        with tempfile.TemporaryDirectory() as root, AgentRuntime(Path(root), b) as runtime:
            view = AgentTools(runtime).dispatch("get_rgbd_view", {"camera": "head"})["result"]
            if view["stale"]:
                view = AgentTools(runtime).dispatch("get_rgbd_view", {"camera": "head"})["result"]
            rgb, depth = _render(b.observe(), b.appearances)
            out[case] = dict(
                image=hashlib.sha256(Path(view["labeled_artifact"]).read_bytes()).hexdigest(),
                rgb=hashlib.sha256(rgb.tobytes()).hexdigest(),
                depth=hashlib.sha256(depth.tobytes()).hexdigest(),
                z_mm=[
                    view["simulated_surfaces_mm"][r["ref"]][2]
                    for r in view["objects"]
                    if r["role"] == "graspable"
                ],
            )
            assert not b.commands
    if triples:
        assert len({r["image"] for r in out.values()}) == len({r["rgb"] for r in out.values()}) == 1
        assert len({r["depth"] for r in out.values()}) == 5
    for key in () if triples else ("high", "low"):
        a, b = out[key + "_a"], out[key + "_b"]
        assert a["image"] == b["image"] and a["rgb"] == b["rgb"] and a["depth"] != b["depth"]
        assert a["z_mm"] == b["z_mm"][::-1]
    report = dict(scope="synthetic_rgbd_only", commands=0, model_requests=0, images=out)
    dest = FOLDER.parent / ("triple_preflight.json" if triples else "paired_preflight.json")
    if dest.exists():
        if json.loads(dest.read_bytes()) != report:
            raise ValueError("Rendering changed. Preserve the original preflight digest.")
    else:
        dest.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")


if __name__ == "__main__":
    FOLDER.mkdir(exist_ok=True)
    for label, _, objects, _ in [*build_pairs(), *build_triples()]:
        path = FOLDER / (label + ".json")
        data = dict(schema_version="g1-mock-scene-v1", entities=objects)
        if not path.exists():
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    preflight()
    preflight(True)
    print(
        len(list(paired_cases())),
        "paired scenes and",
        len(list(paired_cases(True))),
        "triple scenes verified",
    )
