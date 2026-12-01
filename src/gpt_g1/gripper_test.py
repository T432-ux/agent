"""One supervised right-gripper cycle with measured execution feedback."""
from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
RIGHT_TOPIC = "/wbc/right_ee_command"
TARGETS = (0.99, 0.98, 0.97, 0.98, 0.99, 1.0)
VISIBLE_TARGETS = (0.9, 0.8, 0.7, 0.6, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)
STATE_NAMES = ("right", "left", "body", "arms", "head", "waist")
SETTLED_RAW_SPAN = 0.6


class CheckFailed(RuntimeError):
    pass


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def validate_state(snapshot, baseline=None, right_limits=(105, 120.5)):
    """Read usable right-gripper feedback and its device fault/estop signals.

    Other actuator diagnostics are recorded without gating this right-only
    command. Chassis alarms remain available in the observation log.
    """
    for name in ("right", "body"):
        record = snapshot.get(name, {})
        if (record.get("distinct_stamps", 0) < 3 or record.get("regressions", 0)
                or not finite(record.get("age_s")) or not 0 <= record["age_s"] <= 0.35
                or not finite(record.get("advance_age_s")) or not 0 <= record["advance_age_s"] <= 0.35):
            raise CheckFailed(f"Missing/stale/invalid time evidence: {name}")
    msg = snapshot["right"]["message"]
    motors = msg.get("end_state", [])
    if (msg.get("type") != 2 or msg.get("controlled") is not True
            or msg.get("name") != ["right_gripper_joint1"] or len(motors) != 1):
        raise CheckFailed("Unexpected right-gripper layout/control state")
    motor = motors[0]
    if (motor.get("enable") is not True or motor.get("status") not in (0, 1)
            or motor.get("err_code") not in (None, 0)
            or not finite(motor.get("position")) or not 0 <= motor["position"] <= 120.5):
        raise CheckFailed("Unhealthy right-gripper feedback")
    body = snapshot["body"]["message"]
    if body.get("right_end_error") != 0:
        raise CheckFailed("Nonzero or absent right-gripper diagnostic")
    if body.get("right_end_model") != "omnipicker" or body.get("right_arm_estop") is not False:
        raise CheckFailed("Unexpected right tool model or emergency-stop state")
    if baseline and not right_limits[0] <= motor["position"] <= right_limits[1]:
        raise CheckFailed("Right-gripper excursion exceeded the selected test envelope")


def validate_publish_result(value):
    # The deployed native library returned int 1 in a verified isolated-topic
    # loopback (runs/dds_echo_296c546e37), despite the wrapper documenting 0.
    # Neither value proves actuator response: measured feedback is mandatory.
    if value is not None and (type(value) is not int or value not in (0, 1)):
        raise CheckFailed("Publisher reported an unexpected result; command will not be retried")


def validate_step(position, before, direction, max_change):
    if abs(position - before) > max_change:
        raise CheckFailed("Right-gripper movement exceeded the per-step envelope")
    if (position - before) * direction < -0.5:
        raise CheckFailed("Right-gripper feedback moved in the opposite direction")


def validate_stationary_span(positions):
    # Use the same span for initial feedback and post-command settling. The open-jaw
    # read-only capture showed two stationary readings 0.53625 raw units apart.
    if not positions or not all(finite(value) for value in positions) or max(positions) - min(positions) > SETTLED_RAW_SPAN:
        raise CheckFailed("Right gripper is not stationary")


def load_opening_result(directory):
    directory = Path(directory).resolve()
    if not directory.is_relative_to(ROOT / "runs"):
        raise CheckFailed("Prior opening must be a workspace run")
    prior = json.loads((directory / "result.json").read_text())
    supervisor = json.loads((directory / "supervisor.json").read_text())
    commands = prior.get("commands", [])
    if (prior.get("mode") != "right_visible_cycle"
            or prior.get("cleanup") != "dds_shutdown_returned"
            or supervisor.get("worker_exited") is not True or supervisor.get("forced_termination") is not False
            or [c.get("position") for c in commands] != list(VISIBLE_TARGETS[:5])
            or any(c.get("topic") != RIGHT_TOPIC or c.get("response_confirmed") is not True for c in commands)):
        raise CheckFailed("Close continuation requires a completed five-step opening and an exited worker")
    return prior


class Capture:
    """Callbacks only copy bytes; Python parsing happens outside native callbacks."""
    def __init__(self):
        self.lock = threading.Lock()
        self.closed = False
        self.latest = {}
        self.commands = []

    def callback(self, name):
        def receive(payload):
            with self.lock:
                if self.closed:
                    return
                received = time.monotonic()
                record = (received, bytes(payload))
                if name.endswith("_command"):
                    self.commands.append((name, *record))
                else:
                    self.latest[name] = record
        return receive

    def copy(self):
        with self.lock:
            return dict(self.latest), list(self.commands), time.monotonic()


def write_report(path, report):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def worker(output, execute, cycle="small", from_open_run=None):
    output = Path(output)
    targets = VISIBLE_TARGETS[5:] if cycle == "close" else VISIBLE_TARGETS if cycle == "visible" else TARGETS
    right_limits = (105, 120.5) if cycle == "small" else (20, 120.5)
    max_step_change = 6 if cycle == "small" else 25
    (output / "sdk_logs").mkdir()
    config = json.loads((ROOT / "config/robot.json").read_text())
    os.environ.update(LOCATOR_IP=config["locator_ip"], AORTA_DISCOVERY_URI=config["discovery_uri"],
                      DYLOG_log_dir=str(output / "sdk_logs"), DYLOG_DEFAULT_LEVEL="ERROR")
    # Validate the direct route, without changing network configuration.
    sys.path.insert(0, str(ROOT / "vendor/read_only"))
    from read_arm_state import verify_route
    route = verify_route(config["interface"], config["locator_ip"])
    from cosine_bus.agibotdds_py3 import agibotdds as dds
    from genie_msgs_pb.msg.EndState_pb2 import EndState
    from genie_msgs_pb.msg.WholeBodyStatus_pb2 import WholeBodyStatus
    from genie_msgs_pb.msg.HeadState_pb2 import HeadState
    from genie_msgs_pb.msg.WaistState_pb2 import WaistState
    from sensor_msgs_pb.msg.JointState_pb2 import JointState
    from google.protobuf.json_format import MessageToDict

    specs = {"right": ("/hal/right_ee_data", EndState), "left": ("/hal/left_ee_data", EndState),
             "body": ("/hal/whole_body_status", WholeBodyStatus), "arms": ("/hal/arm_joint_state", JointState),
             "head": ("/hal/neck_state", HeadState), "waist": ("/hal/waist_state", WaistState),
             "right_command": (RIGHT_TOPIC, JointState)}
    capture = Capture()
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    history = {name: {"stamp": 0, "distinct": 0, "regressions": 0, "advance_at": 0} for name in STATE_NAMES}
    report = {"started_at": datetime.now(timezone.utc).isoformat(), "mode": f"right_{cycle}_cycle" if execute else "feedback_only",
              "route": route, "commands": [], "command_publishers_created": 0, "other_actuator_commands_sent": 0,
              "service_clients_created": 0, "failure": None, "cleanup": "not_started",
              "source_clock_sync_verified": False, "speed_and_force_configured": False,
              "software_gripper_stop_verified": False, "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    report.update(planned_targets=list(targets), right_raw_limits=list(right_limits), max_raw_change_per_step=max_step_change)
    log = (output / "observations.jsonl").open("x")
    subscriptions = []
    initialized = False
    expected = []

    def snapshot():
        if stopped.is_set():
            raise CheckFailed("Interrupted; no further position targets will be sent")
        raw, observed, now = capture.copy()
        state = {}
        for name in STATE_NAMES:
            if name not in raw:
                continue
            received, payload = raw[name]
            message = specs[name][1]()
            message.ParseFromString(payload)
            decoded = MessageToDict(message, preserving_proto_field_name=True)
            stamp = int(message.header.stamp.sec) * 10**9 + int(message.header.stamp.nanosec)
            evidence = history[name]
            if stamp != evidence["stamp"]:
                if stamp <= 0 or stamp < evidence["stamp"]:
                    evidence["regressions"] += 1
                evidence.update(stamp=stamp, distinct=evidence["distinct"] + 1, advance_at=received)
            state[name] = {"message": decoded, "age_s": now - received,
                           "advance_age_s": now - evidence["advance_at"],
                           "distinct_stamps": evidence["distinct"], "regressions": evidence["regressions"],
                           "source_stamp_ns": stamp, "received_monotonic_s": received}
        for i, (name, received, payload) in enumerate(observed):
            if i >= len(expected) or name != "right_command" or payload != expected[i][1] or received < expected[i][0]:
                raise CheckFailed("Competing/unexpected gripper command observed")
        log.write(json.dumps({"monotonic_s": now, "states": state}, ensure_ascii=False, allow_nan=False) + "\n")
        return state

    try:
        name = "gpt_g1_right_test_" + str(os.getpid())
        if dds.init(name) is False:
            raise CheckFailed("DDS initialization failed")
        initialized = True
        node = dds.Node(name)
        for key, (topic, kind) in specs.items():
            sub = node.create_subscriber(topic, kind, dds.qos(depth=5), capture.callback(key), raw=True)
            if sub is None:
                raise CheckFailed(f"Subscription failed: {topic}")
            subscriptions.append(sub)
        window = deque()
        deadline = time.monotonic() + 7
        baseline = None
        while time.monotonic() < deadline:
            current = snapshot()
            try:
                validate_state(current)
                if current["right"]["message"]["end_state"][0]["status"] != 0:
                    raise CheckFailed("Right gripper not stationary")
                if window:
                    validate_state(current, window[0][1], right_limits)
                    validate_stationary_span([record["right"]["message"]["end_state"][0]["position"] for _, record in window]
                                             + [current["right"]["message"]["end_state"][0]["position"]])
                window.append((time.monotonic(), current))
                if window[-1][0] - window[0][0] >= 1:
                    baseline = current
                    break
            except CheckFailed:
                window.clear()
            stopped.wait(0.025)
        if baseline is None:
            raise CheckFailed("Could not obtain one second of stable right-gripper feedback")
        report["baseline"] = baseline
        report["neck_error_baseline_uninterpreted"] = baseline["body"]["message"].get("neck_error")
        if node.list_publisher or node.list_client or node.list_service:
            raise CheckFailed("Unexpected control handles during feedback acquisition")
        print("Right-gripper feedback ready", flush=True)
        if execute:
            if cycle == "close":
                prior = load_opening_result(from_open_run)
                validate_state(baseline, prior["final"], right_limits)
                expected_raw = prior["commands"][-1]["after_raw"]
                if abs(baseline["right"]["message"]["end_state"][0]["position"] - expected_raw) > 1:
                    raise CheckFailed("Current right-gripper position no longer matches the recorded opening")
                report["continued_from_open_run"] = str(Path(from_open_run).resolve())
            elif abs(baseline["right"]["message"]["end_state"][0]["position"] - 120) > 0.5:
                raise CheckFailed("This cycle test requires the observed closed endpoint near raw 120")
            publisher = node.create_publisher(RIGHT_TOPIC, JointState, dds.qos(depth=1))
            report["command_publishers_created"] = 1
            if len(node.list_publisher) != 1 or node.list_client or node.list_service:
                raise CheckFailed("Unexpected control handles")
            stopped.wait(0.2)
            previous_target = 0.5 if cycle == "close" else 1.0
            for index, target in enumerate(targets):
                current = snapshot()
                validate_state(current, baseline, right_limits)
                before = current["right"]["message"]["end_state"][0]["position"]
                command = JointState(position=[target])
                if [field.name for field, _ in command.ListFields()] != ["position"]:
                    raise CheckFailed("Unexpected command fields")
                started = time.monotonic()
                expected.append((started, command.SerializeToString()))
                event = {"index": index + 1, "topic": RIGHT_TOPIC, "position": target,
                         "started_monotonic_s": started, "before_raw": before, "publish_returned": False}
                report["commands"].append(event)
                write_report(output / "result.json", report)
                native_result = publisher.publish(command)
                event["publish_returned"] = True
                event["publish_result"] = native_result
                print(f"Right gripper target {target:.2f}; waiting for measured response", flush=True)
                validate_publish_result(native_result)
                settled = deque()
                deadline = started + 3
                final = None
                direction = -1 if target < previous_target else 1
                while time.monotonic() < deadline:
                    current = snapshot()
                    validate_state(current, baseline, right_limits)
                    right = current["right"]["message"]["end_state"][0]
                    validate_step(right["position"], before, direction, max_step_change)
                    if ((right["position"] - before) * direction >= 0.3 and right["status"] == 0
                            and current["right"]["received_monotonic_s"] > started):
                        settled.append((time.monotonic(), right["position"], current["right"]["source_stamp_ns"]))
                        while settled and settled[0][0] < time.monotonic() - 0.3:
                            settled.popleft()
                        if (settled[-1][0] - settled[0][0] >= 0.2 and len({s[2] for s in settled}) >= 3
                                and max(s[1] for s in settled) - min(s[1] for s in settled) <= SETTLED_RAW_SPAN):
                            final = current
                            break
                    else:
                        settled.clear()
                    stopped.wait(0.025)
                if final is None:
                    raise CheckFailed("Target response did not settle; no retry or return target sent")
                event.update(after_raw=final["right"]["message"]["end_state"][0]["position"],
                             response_confirmed=True, settled_monotonic_s=time.monotonic())
                report["final"] = final
                write_report(output / "result.json", report)
                previous_target = target
                stopped.wait(0.15)
            if abs(report["final"]["right"]["message"]["end_state"][0]["position"] - 120) > 1:
                raise CheckFailed("Return to closed endpoint not confirmed")
            report["result"] = f"right_{cycle}_cycle_feedback_confirmed"
        else:
            report["result"] = "right_gripper_feedback_received"
    except Exception as exc:
        report["failure"] = f"{type(exc).__name__}: {exc}"
        report["result"] = "stopped_after_command" if report["commands"] else "no_commands_sent"
        print(report["failure"], flush=True)
    finally:
        # Freeze callbacks before teardown; no parsing or file I/O in native callbacks.
        with capture.lock:
            capture.closed = True
            report["observed_gripper_command_count"] = len(capture.commands)
        log.flush()
        log.close()
        report["cleanup"] = "dds_shutdown_started" if initialized else "not_initialized"
        write_report(output / "result.json", report)
        if initialized:
            print("Shutting down this test's DDS session", flush=True)
            dds.shutdown()
            report["cleanup"] = "dds_shutdown_returned"
        report["ended_at"] = datetime.now(timezone.utc).isoformat()
        write_report(output / "result.json", report)
    return 0 if report["failure"] is None else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Perform one fixed cycle on the right gripper")
    parser.add_argument("--cycle", choices=("small", "visible", "close"), default="small", help="Visible cycle opens to 0.5 then closes continuously; close continues a recorded five-step opening")
    parser.add_argument("--from-open-run", type=Path, help="Completed opening directory; only valid with --cycle close")
    parser.add_argument("--worker-output", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if (args.cycle == "close") != (args.from_open_run is not None):
        parser.error("--cycle close requires --from-open-run, and other cycles cannot use it")
    if args.worker_output:
        return worker(args.worker_output, args.execute, args.cycle, args.from_open_run)
    output = ROOT / "runs" / ("right_gripper_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6])
    output.mkdir()
    command = [sys.executable, "-B", "-u", "-m", "gpt_g1.gripper_test", "--worker-output", str(output), "--cycle", args.cycle]
    if args.execute:
        command += ["--execute"]
    if args.from_open_run:
        command += ["--from-open-run", str(args.from_open_run)]
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION="python")
    forced = False
    process = subprocess.Popen(command, cwd=output, env=environment)
    try:
        status = process.wait(timeout=(90 if args.cycle == "visible" else 40) if args.execute else 18)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        forced = True
        process.terminate()
        try:
            status = process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            status = process.wait()
    write_report(output / "supervisor.json", {"returncode": status, "forced_termination": forced,
                                                "worker_exited": process.poll() is not None,
                                                "exiting_is_not_hardware_stop": True})
    print(f"Test files: {output}")
    return 1 if forced else status


if __name__ == "__main__":
    raise SystemExit(main())
