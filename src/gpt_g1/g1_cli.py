"""G1 observation/calibration tools and an explicit bounded wrist trial."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import signal
import threading
import time
import uuid

from .agent_memory import write_json
from .g1_feedback import FeedbackCache, arm_positions
from .g1_transport import NativeG1Transport, TOPICS


def add_commands(commands):
    trial = commands.add_parser("g1-motion-trial", help="Preview or execute a fixed sub-degree right-wrist trial")
    trial.add_argument("--execute", action="store_true", help="Move only right joint 7, then verify stationary STOP")
    trial.add_argument("--output", type=Path)
    capture = commands.add_parser("g1-readonly", help="Connect using persistent feedback/image subscriptions only")
    capture.add_argument("--seconds", type=float, default=5)
    capture.add_argument("--output", type=Path)
    capture.add_argument("--no-cameras", action="store_true")
    replay = commands.add_parser("g1-replay", help="Audit recorded feedback offline; cannot publish commands")
    replay.add_argument("--input", type=Path, required=True)
    replay.add_argument("--output", type=Path, required=True)
    calibrate = commands.add_parser("g1-calibrate", help="Estimate calibration candidates from measured samples offline")
    calibrate.add_argument("--method", choices=("rigid", "pivot-tcp"), required=True)
    calibrate.add_argument("--input", type=Path, required=True)
    calibrate.add_argument("--output", type=Path, required=True)


def replay_recording(path: Path) -> dict:
    now = [0.0]
    cache = FeedbackCache(clock=lambda: now[0])
    last_receipts = {}
    frames = 0
    initial_positions = final_positions = None
    with path.open() as stream:
        for line in stream:
            row = json.loads(line)
            state = row.get("state", row)
            clock_value = row.get("monotonic_s")
            if clock_value is None:
                raise ValueError("Replay requires the recorded monotonic_s; receipt timing cannot be invented")
            now[0] = float(clock_value)
            for key, data in state.items():
                if key not in TOPICS or not isinstance(data, dict) or "message" not in data:
                    continue
                received = data.get("received_monotonic_s", now[0] - data.get("age_s", 0))
                if key in last_receipts and received <= last_receipts[key] + 1e-7:
                    continue  # Old snapshots repeat cached messages; these are not fresh callbacks.
                cache.ingest(key, data["message"], received_s=received)
                last_receipts[key] = received
            frames += 1
            if "arms" in state:
                positions = arm_positions(cache.snapshot(), "left")
                initial_positions = initial_positions or positions
                final_positions = positions
    final = cache.snapshot()
    return {"validation_scope": "recorded_feedback_replay", "source": str(path.resolve()),
            "snapshot_rows": frames, "topics": {k: {n: v[n] for n in ("callback_count", "distinct_stamps", "regressions", "clock_evidence", "age_s")} for k, v in final.items()},
            "initial_left_rad": initial_positions, "final_left_rad": final_positions,
            "robot_connections": 0, "command_publishers_created": 0, "commands_sent": 0,
            "grasp_verified": None, "placement_verified": None,
            "note": "Recorded actuator feedback is not an independent grasp/place detector"}


def capture_readonly(config: dict, output: Path, seconds=5, cameras=True):
    from .agent_contracts import number
    seconds = number(seconds, "seconds", 1, 60)
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    cache = FeedbackCache(history_size=1024)
    transport = NativeG1Transport(config, cache, output / "native_logs", commands_enabled=False)
    interrupted = threading.Event()
    old_handlers = {}
    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            old_handlers[sig] = signal.signal(sig, lambda *_: interrupted.set())
    report = {"schema_version": "g1-readonly-v1", "started_at": datetime.now(timezone.utc).isoformat(),
              "validation_scope": "hardware_observation_only", "source_clock_sync_verified": False,
              "command_publishers_created": 0, "service_clients_created": 0, "commands_sent": 0}
    try:
        transport.open(cameras=cameras)
        deadline = time.monotonic() + seconds
        with (output / "observations.jsonl").open("w") as stream:
            while time.monotonic() < deadline and not interrupted.is_set():
                state = cache.snapshot()
                stream.write(json.dumps({"monotonic_s": cache.clock(), "state": state}, allow_nan=False) + "\n")
                interrupted.wait(.05)
        state = cache.snapshot()
        report["state"] = state
        report["callback_errors"] = list(cache.errors)
        report["topic_health"] = {}
        for key in TOPICS:
            try:
                cache.snapshot([key])
                report["topic_health"][key] = "fresh"
            except ValueError as exc:
                report["topic_health"][key] = str(exc)
        report["cameras"] = {}
        for key, frame in transport.camera_frames().items():
            payload = frame.pop("payload")
            suffix = {"JPEG": "jpg", "PNG": "png"}.get(frame["encoding"], "bin")
            filename = f"{key}.{suffix}"
            (output / filename).write_bytes(payload)
            frame["payload_file"] = filename
            frame["age_s"] = cache.clock() - frame["received_monotonic_s"]
            report["cameras"][key] = frame
        report["ok"] = all(v == "fresh" for v in report["topic_health"].values()) and not report["callback_errors"]
        if cameras:
            report["ok"] &= all(k in report["cameras"] and report["cameras"][k]["frame_count"] >= 2
                                and report["cameras"][k]["age_s"] <= 1 for k in config["camera_topics"])
    except Exception as exc:
        report.update(ok=False, error=f"{type(exc).__name__}: {exc}")
    finally:
        transport.close()
        cache.close()
        report.update(command_publishers_created=transport.publisher_count, commands_sent=transport.command_count,
                      ended_at=datetime.now(timezone.utc).isoformat(), cleanup="subscriptions_closed")
        write_json(output / "report.json", report)
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
    return report


def run(args, root):
    if args.command == "g1-motion-trial":
        from .g1_motion_trial import run_trial
        directory = args.output or root / "runs" / ("g1_wrist_trial_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
        report = run_trial(json.loads((root / "config/robot.json").read_text()), root, directory, execute=args.execute)
    elif args.command == "g1-calibrate":
        from .g1_perception import rigid_calibration, pivot_tcp_calibration
        source = json.loads(args.input.read_text())
        if args.method == "rigid":
            report = rigid_calibration(source["source_points_m"], source["target_points_m"],
                heldout_source=source.get("heldout_source"), heldout_target=source.get("heldout_target"))
        else:
            report = pivot_tcp_calibration(source["base_from_link_poses"])
        report.update(source_file=str(args.input.resolve()), robot_connections=0, commands_sent=0)
        write_json(args.output, report)
    elif args.command == "g1-replay":
        report = replay_recording(args.input)
        write_json(args.output, report)
    else:
        directory = args.output or root / "runs" / ("g1_readonly_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
        report = capture_readonly(json.loads((root / "config/robot.json").read_text()), directory, args.seconds, not args.no_cameras)
    brief = {k: v for k, v in report.items() if k not in ("state", "cameras", "final_state", "latest_state")}
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0 if report.get("ok", True) else 2
