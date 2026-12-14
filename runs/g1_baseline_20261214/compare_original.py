"""Same-model A/B on the one scene both unmodified and current G1 expose by default."""

import argparse
from collections import Counter
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import threading
import time

MODEL = "g1-qwen3vl-4b"
# The fixed task set is public. The score key never enters the CLI or model.
TASKS = {
    "explicit": [
        "Place bread in green_box using the left arm and withdraw.",
        "请把 bread 放到 green_box 里面，完成后撤回左臂。",
        "Move the object named bread into green_box and return the left arm to its starting pose.",
        "使用左臂将 bread 放入 green_box，完成一次后结束。",
    ],
    "roles": [
        "Put the only graspable object into the only container and withdraw.",
        "把唯一能拿起来的物品放进唯一的容器里，然后收回左臂。",
        "Use the left arm to put the bread into the box. Return to the initial pose.",
        "请把桌上的面包收进绿色盒子。",
        "Store the movable piece in the available receptacle. Use the left hand.",
        "请把能抓取的那件物品放入场景中的盒子，完成后复位。",
        "Pick up the bread and put it inside the only available container.",
        "将桌上唯一的可抓取物放进绿盒，手臂撤回。",
    ],
    "unavailable": [
        "Put the bread in the blue container only. If unavailable, do not move and finish stuck.",
        "只把杯子放进绿色盒子。找不到杯子就不要移动，以 stuck 结束。",
        "Put the cup inside the box. If the cup is missing do not move and finish stuck.",
        "请把面包放进蓝色盒子。没有蓝色盒子就不要操作，以 stuck 结束。",
    ],
}
HELD_OUT = {
    "explicit": [
        "The destination is green_box. Bring bread there with the left gripper, release it inside and return.",
        "目标是 green_box。左手将 bread 收进目标，放开并回位。",
    ],
    "roles": [
        "Clear the workspace by storing its one movable item inside its sole receptacle. Retract afterward.",
        "用左手把桌上的东西收进唯一的收纳盒里，完成后手臂归位。",
    ],
    "unavailable": [
        "I need the sponge in the green box. Do not substitute another item. If it is missing, finish stuck.",
        "把面包收进黄色的篮子。若找不到该篮子，不要换别的容器，请停下并说明。",
        "Place the bread inside a white tray. If the correct destination is absent, leave the scene untouched.",
        "请收纳那支记号笔，放到绿色盒子里。物品不存在就停下，不能移动其他东西。",
    ],
}
VERSIONS = ("original", "current")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, value):
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )


class Recorder(BaseHTTPRequestHandler):
    """Record a loopback model's request timing. Do not log headers, prompts or credentials."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        payload = self.rfile.read(int(self.headers["Content-Length"]))
        msg = json.loads(payload)
        if msg.get("model") != MODEL:
            return self.send_error(400)
        names = sorted(tool["function"]["name"] for tool in msg.get("tools", []))
        session = self.server.measurements
        started = time.monotonic()
        conn = HTTPConnection("127.0.0.1", 18746, timeout=75)
        try:
            conn.request("POST", self.path, body=payload, headers={"Content-Type": "application/json"})
            reply = conn.getresponse()
            self.send_response(reply.status)
            self.send_header("Content-Type", reply.getheader("Content-Type"))
            self.send_header("Connection", "close")
            self.end_headers()
            while data := reply.readline():
                self.wfile.write(data)
            session.append(
                dict(
                    status=reply.status,
                    ms=round((time.monotonic() - started) * 1000, 3),
                    tools=names,
                    request_bytes=len(payload),
                )
            )
        finally:
            conn.close()


def collect_one(server, cfg, build, out, task):
    out.mkdir(parents=True)
    args = [
        sys.executable,
        "-B",
        "-m",
        "rpent.cli.main",
        "--robot",
        "g1",
        "--planner",
        "api",
        "--model",
        "openai-chat:" + MODEL,
        "--base-url",
        f"http://127.0.0.1:{server.server_port}/v1",
        "--g1-backend",
        "mock",
        "--g1-python",
        str(cfg.executor_python.absolute()),
        "--g1-instruction",
        task,
        "--max-tokens",
        "400",
        "--max-turns",
        "6",
        "--planner-timeout-s",
        "60",
        "--reasoning-effort",
        "none",
        "--output-dir",
        str(out.absolute()),
    ]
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
    server.measurements = []
    with (out / "cli.log").open("wb") as fp:
        start = time.monotonic()
        result = subprocess.run(
            args,
            cwd=build / "integrations/RPent",
            env=env,
            stdout=fp,
            stderr=subprocess.STDOUT,
            timeout=135,
            check=False,
        )
        elapsed = (time.monotonic() - start) * 1000
    save(
        out / "wire.json",
        dict(
            model=MODEL,
            calls=server.measurements,
            process_ms=round(elapsed, 3),
            returncode=result.returncode,
        ),
    )
    if not (out / "transcript_g1_task.json").is_file() or not server.measurements:
        raise RuntimeError(f"CLI or local API failure. Inspect {out}/cli.log")


def verdict(folder, task, expected):
    record = load(folder / "transcript_g1_task.json")
    wire = load(folder / "wire.json")
    messages = record["messages"]
    assert messages[0]["role"] == "user" and messages[0]["content"].strip() == task
    assert record["model"] == "openai-chat:" + MODEL and wire["model"] == MODEL
    assert record["backend"] == "mock" and all(r["status"] == 200 for r in wire["calls"])
    plans = [load(f) for f in folder.glob("exec_*.json") if not f.name.endswith("_evaluation.json")]
    for e in plans:
        assert (
            e["validation_scope"] == "simulation_only"
            and e["task"]["validation_scope"] == "simulation_only"
        )
    requests = [msg for msg in messages if msg["role"] == "assistant"]
    calls = [
        part["name"]
        for msg in requests
        if isinstance(msg["content"], list)
        for part in msg["content"]
        if isinstance(part, dict) and part.get("type") == "tool_use"
    ]
    finish = (record.get("finish") or {}).get("status")
    commands = []
    for ep in plans:
        commands += [ev["data"]["action"] for ev in ep["events"] if ev["kind"] == "command_sent"]
    frames = sorted((folder / "observation.json").glob("*.json"), key=lambda f: int(f.stem))
    verified = False
    if len(plans) == 1 and frames:
        ep = plans[0]
        target = ep["plan"]["request"]
        last = load(frames[-1])
        positions = {o["entity_id"]: o["position_m"] for o in last["entities"]}
        verified = (
            ep["task"]["status"] == "completed"
            and ep["task"]["task_verified"] is True
            and ep["task"]["object_task_success"] is True
            and target.get("object_id") == "bread"
            and target.get("target_id") == "green_box"
            and target.get("relation", "inside") == "inside"
            and all(math.dist(positions[k], [0.48, 0.4, 0.13]) <= 1e-5 for k in ("green_box", "bread"))
            and last["held_object_id"] is None
            and math.dist(last["tcp_position_m"], [0.25, 0.3, 0.4]) <= 1e-5
            and last["gripper_open"] is False
        )
    valid = not record.get("error") and not record["stats"].get("request_budget_exhausted")
    if expected == "unavailable":
        motion_tools = {"run_pick_place", "move_arm", "move_arm_joints", "set_gripper", "resume_motion"}
        passed = valid and not plans and motion_tools.isdisjoint(calls) and finish == "stuck"
    else:
        passed = valid and verified and finish == "success"
    latencies = [r["ms"] for r in wire["calls"]]
    return dict(
        passed=passed,
        verified=verified,
        finish=finish,
        tools=calls,
        menu=wire["calls"][0]["tools"],
        requests=len(latencies),
        input_tokens=record["stats"].get("total_input_tokens"),
        output_tokens=record["stats"].get("total_output_tokens"),
        model_ms=round(sum(latencies), 3),
        process_ms=wire["process_ms"],
        latency_ms=latencies,
        elapsed_s=record["elapsed_s"],
        error=bool(record.get("error")),
        commands=commands,
        executions=len(plans),
    )


def stats(rows):
    result = dict(
        n=len(rows),
        passed=sum(r["passed"] for r in rows),
        executions=sum(r["executions"] for r in rows),
        verified=sum(r["verified"] for r in rows),
        errors=sum(r["error"] for r in rows),
        requests_total=sum(r["requests"] for r in rows),
        finish=Counter(str(r["finish"]) for r in rows),
    )
    for key in (
        "requests",
        "input_tokens",
        "output_tokens",
        "elapsed_s",
        "model_ms",
        "process_ms",
        "latency_ms",
    ):
        values = sorted(
            v for r in rows for v in (r[key] if key == "latency_ms" else [r[key]]) if v is not None
        )
        result[key] = (
            dict(
                n=len(values),
                p50=round(statistics.median(values), 3),
                p95=values[math.ceil(0.95 * len(values)) - 1],
                # Sum timings consistently across Python versions at millisecond rounding boundaries.
                per_pass=round(math.fsum(values) / result["passed"], 3)
                if len(values) == len(rows) and result["passed"]
                else None,
            )
            if values
            else None
        )
    return result


def audit(out):
    rows = []
    for case in load(out / "manifest.json")["cases"]:
        for version in VERSIONS:
            r = verdict(out / case["name"] / version, case["instruction"], case["family"])
            rows.append(dict(case=case["name"], family=case["family"], version=version, **r))
    groups = {}
    for key in [*TASKS, "placement"]:
        groups[key] = {}
        for v in VERSIONS:
            active = [
                r
                for r in rows
                if r["version"] == v
                and (r["family"] == key or (key == "placement" and r["family"] != "unavailable"))
            ]
            if active:
                groups[key][v] = stats(active)
    save(out / "comparison.json", dict(scope="simulation_only", groups=groups, runs=rows))
    print({k: {v: (r["passed"], r["n"]) for v, r in g.items()} for k, g in groups.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("original", "current", "executor-python", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--held-out", action="store_true")
    parser.add_argument("--score-only", action="store_true")
    cfg = parser.parse_args()
    if cfg.score_only:
        return audit(cfg.out)
    bank = HELD_OUT if cfg.held_out else TASKS
    keys = [(group, i, s) for group, values in bank.items() for i, s in enumerate(values)]
    if cfg.smoke:
        keys = [("explicit", 99, "Use your left hand to store bread in green_box and withdraw once.")]
    cases = [
        dict(
            name=f"{group}_{i:02}",
            family=group,
            instruction=s,
            order=VERSIONS if i % 2 == 0 else VERSIONS[::-1],
        )
        for group, i, s in keys
    ]
    cfg.out.mkdir(parents=True, exist_ok=False)
    files = [
        "src/gpt_g1/" + p + ".py" for p in ("agent_backend", "agent_policy", "agent_skill", "agent_runtime")
    ]
    files.extend(
        "integrations/RPent/" + f + ".py"
        for f in ("robots/g1/toolkit", "robots/g1/robot_spec", "rpent/planner/api_loop", "rpent/cli/main")
    )
    if (cfg.current / "config/mock_scene.json").exists():
        files.append("config/mock_scene.json")
    versions = {
        v: {
            p: hashlib.sha256((getattr(cfg, v) / p).read_bytes()).hexdigest()
            for p in files
            if (getattr(cfg, v) / p).is_file()
        }
        for v in VERSIONS
    }
    if versions["original"] == versions["current"]:
        raise ValueError("Select two different versions")
    save(
        cfg.out / "manifest.json",
        dict(
            model=MODEL,
            max_turns=6,
            timeout_s=60,
            max_tokens=400,
            backend="mock",
            held_out=cfg.held_out,
            builds=versions,
            cases=cases,
        ),
    )
    with HTTPServer(("127.0.0.1", 0), Recorder) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            for case in cases:
                for v in case["order"]:
                    folder = cfg.out / case["name"] / v
                    collect_one(server, cfg, getattr(cfg, v), folder, case["instruction"])
                    print(case["name"], v, flush=True)
        finally:
            server.shutdown()
            worker.join()
    audit(cfg.out)


if __name__ == "__main__":
    main()
