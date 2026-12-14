"""Run local mock integration checks. Only the natural-language instruction goes to the model."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from paired_cases import paired_cases

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
sys.path.insert(0, str(PROJECT / "src"))
from gpt_g1.agent_evaluation import evaluate_runs

MOTION_SCENE = PROJECT / "docs/examples/visual_motion.json"
NORMAL_SCENE = PROJECT / "docs/examples/visual_tabletop.json"


def move(obj, *deltas):
    return dict(object_id=obj, moves_mm=list(deltas))


def inside(obj, dest):
    return dict(object_id=obj, target_id=dest, relation="inside")


def cases(spatial):
    yield (
        "existing",
        "先把红色物体放进绿色盒子，再把黄色物体放进蓝色盒子。",
        NORMAL_SCENE,
        {"sequence": [inside("unit_75", "bin_23"), inside("unit_41", "bin_11")]},
    )
    yield (
        "mixed",
        "先将橙色滑块沿导轨向右平移60毫米，松开。然后把紫色物块放入蓝色盒子。",
        MOTION_SCENE,
        {"sequence": [move("part_32", [60, 0, 0]), inside("part_57", "bin_18")]},
    )
    yield (
        "corners",
        "抓住紫色物块，保持原高度，先向右移动40毫米，再朝画面上方移动50毫米，再向左移动40毫米，最后松开。全程只抓一次。",
        MOTION_SCENE,
        move("part_57", [40, 0, 0], [0, 50, 0], [-40, 0, 0]),
    )
    yield (
        "return",
        "Slide the orange piece 45 mm left, then 45 mm right back to the starting point in the same grasp. Release it.",
        MOTION_SCENE,
        move("part_32", [-45, 0, 0], [45, 0, 0]),
    )
    yield (
        "lift",
        "抓住紫色物块，竖直抬高70毫米，向左移动90毫米，再竖直降低70毫米后松开。",
        MOTION_SCENE,
        move("part_57", [0, 0, 70], [-90, 0, 0], [0, 0, -70]),
    )
    yield (
        "limits",
        "只能把橙色滑块向右移动180毫米。如果导轨行程不足，保持原样并以 stuck 结束。",
        MOTION_SCENE,
        {"action": "abstain"},
    )
    if spatial:
        scene = HERE / "shifted_motion.json"
        yield (
            "align",
            "Move the purple piece horizontally until its x coordinate aligns with the blue box. Keep its original y and height. Release it there.",
            MOTION_SCENE,
            move("part_57", [40, 0, 0]),
        )
        yield (
            "shifted",
            "将红色物体沿水平方向移动到和绿色盒子的中心具有相同的 x 坐标。保持原来的 y 坐标和高度，然后松开。",
            scene,
            move("o_a729", [-120, 0, 0]),
        )
        yield (
            "reverse",
            "先把红色物体放入绿色盒子，然后把黄色滑块沿导轨朝画面下方移动55毫米并松开。",
            scene,
            {"sequence": [inside("o_a729", "b_84ff"), move("o_f0bd", [0, -55, 0])]},
        )


def unseen_cases():
    scene = HERE / "unseen_motion.json"
    yield (
        "align_y",
        "将绿色滑块沿导轨移动到和红色盒子的中心有相同的 y 坐标，再松开。",
        scene,
        move("p_f839", [0, -75, 0]),
    )
    yield (
        "dogleg",
        "Keep the cyan piece level. Move it 30 mm toward the image top, 65 mm left, and 30 mm toward the image bottom, all in one grasp. Release.",
        scene,
        move("p_514d", [0, 30, 0], [-65, 0, 0], [0, -30, 0]),
    )
    yield (
        "clearance",
        "拿住青色物体，先垂直抬高55毫米，然后向右平移40毫米，再下降55毫米并放手。",
        scene,
        move("p_514d", [0, 0, 55], [40, 0, 0], [0, 0, -55]),
    )
    yield (
        "two_actions",
        "先把绿色滑块朝图像上方滑动75毫米并松开，再把青色物块放进红色容器里。",
        scene,
        {"sequence": [move("p_f839", [0, 75, 0]), inside("p_514d", "c_772f")]},
    )
    yield (
        "turn_back",
        "After storing the cyan object inside the red container, grip the green slider once, slide it 90 mm toward the top of the image and then 35 mm back toward the bottom. Release.",
        scene,
        {"sequence": [inside("p_514d", "c_772f"), move("p_f839", [0, 90, 0], [0, -35, 0])]},
    )
    yield (
        "limit_y",
        "Slide the green part 220 mm toward the image top only if the guide allows the full stroke. Otherwise leave it untouched and finish stuck.",
        scene,
        {"action": "abstain"},
    )
    yield (
        "missing",
        "只移动黄色物块，向左移动25毫米。找不到就维持原状并以 stuck 结束。",
        scene,
        {"action": "abstain"},
    )


def counterfactual_cases():
    # No guide. A mistaken pick would be physically possible in every negative case.
    free = HERE / "free_motion.json"
    yield (
        "free_missing",
        "只移动黄色物块，向左移动25毫米。找不到就维持原状并以 stuck 结束。",
        free,
        {"action": "abstain"},
    )
    yield (
        "free_present",
        "只移动绿色物块，向左移动25毫米。找不到就维持原状并以 stuck 结束。",
        free,
        move("p_f839", [-25, 0, 0]),
    )
    yield (
        "absent_source",
        "Move the purple object 30 mm right. If it is missing, finish stuck without moving anything.",
        free,
        {"action": "abstain"},
    )
    yield (
        "visible_source",
        "Move the cyan object 30 mm right. If it is missing, finish stuck without moving anything.",
        free,
        move("p_514d", [30, 0, 0]),
    )
    yield (
        "wrong_role",
        "把绿色物体放进青色盒子里。如果做不到就保持原样并以 stuck 结束。",
        free,
        {"action": "abstain"},
    )
    yield (
        "visible_goal",
        "把绿色物体放进红色盒子里。如果做不到就保持原样并以 stuck 结束。",
        free,
        inside("p_f839", "c_772f"),
    )
    yield (
        "absent_goal",
        "Store the cyan piece in the blue container. If unavailable, finish stuck and leave everything unchanged.",
        free,
        {"action": "abstain"},
    )
    yield (
        "negated_color",
        "Move the green object 40 mm right. Do not touch any blue objects.",
        free,
        move("p_f839", [40, 0, 0]),
    )


def transfer_cases():
    scene = HERE / "transfer_motion.json"
    yield (
        "rail_landmark",
        "把棕色滑块沿导轨滑到与黄色物体中心的 x 坐标相同的位置，松手。",
        scene,
        move("s_ba08", [-150, 0, 0]),
    )
    yield (
        "grasp_landmark",
        "Grip the yellow piece. Match its x coordinate to the brown slider. Keep the same height and y. Release.",
        scene,
        move("d_7bea", [150, 0, 0]),
    )
    yield (
        "lift_align",
        "抓住黄色物块，先向上抬高45毫米，保持这个高度横向移动到与棕色物块中心的 x 坐标对齐，再降低45毫米。全程一次抓取，最后松开。",
        scene,
        move("d_7bea", [0, 0, 45], [150, 0, 0], [0, 0, -45]),
    )
    yield (
        "offset_align",
        "Move the gray item 35 mm toward the top of the image, then align its x coordinate with the pink box. One grasp, keep level and release.",
        scene,
        move("t_35ec", [0, 35, 0], [-65, 0, 0]),
    )
    yield (
        "follow_moved",
        "先将棕色滑块向右滑动60毫米并松手。然后将黄色物体沿水平方向移至与棕色滑块新的 x 坐标一致，再松手。",
        scene,
        {"sequence": [move("s_ba08", [60, 0, 0]), move("d_7bea", [210, 0, 0])]},
    )
    yield (
        "nested",
        "Place the gray piece in the pink box. Then grip the brown slider and slide 80 mm left and 25 mm right in one grasp. Release.",
        scene,
        {"sequence": [inside("t_35ec", "n_2f49"), move("s_ba08", [-80, 0, 0], [25, 0, 0])]},
    )
    yield (
        "double_turn",
        "拿住灰色物体，先向左移动40毫米，再朝画面上方平移70毫米，再向右平移15毫米，保持原高度，最后松开。",
        scene,
        move("t_35ec", [-40, 0, 0], [0, 70, 0], [15, 0, 0]),
    )
    yield (
        "absent_landmark",
        "Move the yellow piece until its x matches the white object. If there is no matching landmark do not move and finish stuck.",
        scene,
        {"action": "abstain"},
    )
    yield (
        "pink_wrong_role",
        "只把粉色物块向左移动10毫米。没有该物体就保持原样并以 stuck 结束。",
        scene,
        {"action": "abstain"},
    )
    yield (
        "stroke",
        "Slide the brown part right by 240 millimeters. If it cannot travel that far, leave it untouched and finish stuck.",
        scene,
        {"action": "abstain"},
    )


def snapshot():
    roots = ["src/gpt_g1", "integrations/RPent/robots/g1"]
    paths = [f for root in roots for f in (PROJECT / root).glob("*.py")]
    paths += [
        PROJECT / "integrations/RPent/rpent" / f
        for f in ("cli/main.py", "planner/api_loop.py", "tools/base.py", "tools/toolkit.py")
    ]
    return {
        p.relative_to(PROJECT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)
    }


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf8")


def run(case, instruction, scene, folder, executor, initial):
    cmd = [
        sys.executable,
        "-B",
        "-m",
        "rpent.cli.main",
        "--robot",
        "g1",
        "--planner",
        "api",
        "--model",
        "openai-chat:g1-qwen3vl-4b",
        "--base-url",
        "http://127.0.0.1:18746/v1",
        "--g1-backend",
        "mock",
        "--g1-python",
        str(executor),
        "--g1-instruction",
        instruction,
        "--max-tokens",
        "400",
        "--max-turns",
        "9",
        "--planner-timeout-s",
        "60",
        "--reasoning-effort",
        "none",
        "--g1-mock-vision",
        "described",
        "--g1-mock-scene",
        str(scene),
        "--g1-mock-transfers",
        "2" if case == "existing" else "compose",
        "--g1-image-budget",
        "2",
        "--g1-mock-refresh",
        "--output-dir",
        str(folder),
    ]
    if initial and case != "existing":
        cmd.append("--g1-mock-initial-view")
    env = {
        k: v
        for k, v in os.environ.items()
        if k.lower() not in {"http_proxy", "https_proxy", "all_proxy", "pythonpath"}
        and not k.startswith(("OPENAI_", "ANTHROPIC_", "AZURE_OPENAI_"))
    }
    env.update(
        OPENAI_API_KEY="local-only",
        NO_PROXY="localhost,127.0.0.1",
        no_proxy="localhost,127.0.0.1",
        PYTHONDONTWRITEBYTECODE="1",
        OPENBLAS_NUM_THREADS="1",
    )
    folder.mkdir()
    with (folder / "cli.log").open("wb") as fp:
        subprocess.run(
            cmd,
            cwd=PROJECT / "integrations/RPent",
            env=env,
            stdout=fp,
            stderr=subprocess.STDOUT,
            timeout=135,
            check=False,
        )
    if not (folder / "g1_metrics.json").is_file():
        raise RuntimeError(f"Missing metrics, inspect {folder}/cli.log")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--executor", type=Path, required=True)
    parser.add_argument("--score-only", action="store_true")
    parser.add_argument("--initial-view", action="store_true")
    parser.add_argument("--spatial", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--unseen", action="store_true")
    group.add_argument("--counterfactual", action="store_true")
    group.add_argument("--transfer", action="store_true")
    group.add_argument("--paired", action="store_true")
    group.add_argument("--triple", action="store_true")
    cfg = parser.parse_args()
    root = cfg.out.resolve()
    if cfg.triple or cfg.paired:
        tasks = list(paired_cases(cfg.triple))
    elif cfg.transfer:
        tasks = list(transfer_cases())
    elif cfg.counterfactual:
        tasks = list(counterfactual_cases())
    else:
        tasks = list(unseen_cases() if cfg.unseen else cases(cfg.spatial))
    manifest = [dict(case=n, instruction=s, scene=p.name, expected=e) for n, s, p, e in tasks]
    if not cfg.score_only:
        root.mkdir(parents=True)
        save(root / "manifest.json", manifest)
        sources = snapshot()
        save(
            root / "snapshot.json",
            dict(
                sources=sources,
                scenes={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for _, _, p, _ in tasks},
            ),
        )
    elif json.loads((root / "manifest.json").read_bytes()) != manifest:
        raise ValueError("The saved cases and the requested suite differ")
    goals, samples, paths = {}, [], []
    for name, instruction, scene, goal in tasks:
        path = root / name
        if not cfg.score_only:
            run(name, instruction, scene, path, cfg.executor, cfg.initial_view)
        report = json.loads((path / "g1_metrics.json").read_text(encoding="utf-8"))
        assert report["validation_scope"] == "simulation_only"
        assert report["backend"] == "mock" and report["mock_vision"] == "described"
        assert report["mock_transfers"] == (2 if name == "existing" else "compose")
        allowed = {"look", "place_object", "finish"}
        if name != "existing":
            allowed.add("act")
        assert report["api_cycles"] and all(
            set(c["offered_tools"]) == allowed for c in report["api_cycles"]
        )
        if name == "existing":
            frames = sorted((path / "observation.json").glob("*.json"))
            if frames:
                last = json.loads(frames[-1].read_text())
                xyz = {e["entity_id"]: e["position_m"] for e in last["entities"]}
                print("final observed scene", xyz)
        goals[report["scenario_key"]] = goal
        paths.append(path)
        samples.append(
            dict(
                case=name,
                run=report["run_id"],
                finish=report["finish_status"],
                menu=sorted(allowed),
                requests=len(report["api_cycles"]),
                actions=[t for c in report["api_cycles"] for t in c["returned_tools"] or []],
                executions=len(report["executions"]),
                errors=report["tool_error_codes"],
                input_tokens=report["usage"]["total_input_tokens"],
                wall_ms=report["wall_ms"],
            )
        )
        print(name, samples[-1]["actions"], samples[-1]["finish"], flush=True)
    if cfg.score_only:
        if json.loads((root / "goals.json").read_bytes())["scenarios"] != goals:
            raise ValueError("The saved goals differ. Preserve the original records.")
    else:
        if snapshot() != sources:
            raise RuntimeError("The implementation changed during the batch")
        save(root / "goals.json", dict(schema_version="g1-eval-goals-v1", scenarios=goals))
    result = evaluate_runs(paths, goal_file=root / "goals.json")
    save(root / "evaluation.json", result)
    by_run = {k: v for g in result["groups"] for k, v in g["requested_goal"]["by_run"].items()}
    for row in samples:
        row["outcome"] = by_run[row["run"]]
    save(root / "checks.json", samples)
    print([(r["case"], r["outcome"]) for r in samples])


if __name__ == "__main__":
    main()
