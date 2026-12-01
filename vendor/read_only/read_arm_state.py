#!/usr/bin/env python3
"""Collect arm feedback only; never create command publishers or service clients."""

from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time


TOPIC = "/hal/arm_joint_state"
ROBOT_IP = "10.42.0.101"
JOINT_NAME_SCHEMES = {
    "feedback_left_right": [
        f"{side}_arm_joint{index}"
        for side in ("left", "right")
        for index in range(1, 8)
    ],
    "sdk_joint_l_r": [
        f"Joint{index}_{side}"
        for side in ("l", "r")
        for index in range(1, 8)
    ],
}


def recognized_joint_names(names):
    for scheme, ordered_names in JOINT_NAME_SCHEMES.items():
        if len(names) == 14 and set(names) == set(ordered_names):
            return scheme, ordered_names
    return None, []


def message_record(message):
    received_monotonic_ns = time.monotonic_ns()
    received_wall_ns = time.time_ns()
    source_seconds = int(message.header.stamp.sec)
    source_nanoseconds = int(message.header.stamp.nanosec)
    record = {
        "received_monotonic_ns": received_monotonic_ns,
        "received_wall_ns": received_wall_ns,
        "source_timestamp_ns": source_seconds * 1_000_000_000 + source_nanoseconds,
        "source_stamp_valid": source_seconds >= 0
        and 0 <= source_nanoseconds < 1_000_000_000
        and (source_seconds != 0 or source_nanoseconds != 0),
        "name": list(message.name),
    }
    for source_name, output_name in (
        ("position", "position_rad"),
        ("velocity", "velocity_rad_s"),
        ("effort", "effort_raw"),
    ):
        record[output_name] = [
            float(value) if math.isfinite(float(value)) else None
            for value in getattr(message, source_name)
        ]
    record["positions_valid"] = (
        len(record["position_rad"]) == 14
        and all(value is not None for value in record["position_rad"])
    )
    record["joint_name_scheme"] = recognized_joint_names(record["name"])[0]
    return record


class ArmSamples:
    def __init__(self):
        self.lock = threading.Lock()
        self.records = deque(maxlen=5000)
        self.callback_count = 0
        self.callback_errors = deque(maxlen=20)
        self.closed = False

    def receive(self, message):
        try:
            record = message_record(message)
        except Exception as error:
            with self.lock:
                self.callback_errors.append(f"{type(error).__name__}: {error}")
            return
        with self.lock:
            if not self.closed:
                self.callback_count += 1
                record["callback_index"] = self.callback_count
                self.records.append(record)

    def finish(self):
        with self.lock:
            self.closed = True
            return list(self.records), self.callback_count, list(self.callback_errors)


def summarize(records, callback_count, callback_errors, ended_monotonic_ns):
    latest = records[-1] if records else None
    timestamps = [record["source_timestamp_ns"] for record in records]
    summary = {
        "callback_count": callback_count,
        "saved_sample_count": len(records),
        "omitted_older_samples": callback_count - len(records),
        "callback_errors": callback_errors,
        "distinct_source_timestamps": len(set(timestamps)),
        "source_timestamp_regressions": sum(
            later < earlier for earlier, later in zip(timestamps, timestamps[1:])
        ),
        "invalid_position_samples": sum(
            not record["positions_valid"] for record in records
        ),
        "invalid_source_stamp_samples": sum(
            not record["source_stamp_valid"] for record in records
        ),
        "unrecognized_name_samples": sum(
            recognized_joint_names(record["name"])[0] is None for record in records
        ),
        "name_layout_changes": sum(
            earlier["name"] != later["name"]
            for earlier, later in zip(records, records[1:])
        ),
        "velocity_field_lengths": sorted({len(record["velocity_rad_s"]) for record in records}),
        "effort_field_lengths": sorted({len(record["effort_raw"]) for record in records}),
        "clock_sync_verified": False,
        "latest": latest,
        "joint_table": [],
    }
    if latest is None:
        summary["read_result"] = "no_messages"
        return summary

    summary["last_callback_age_ms"] = (
        ended_monotonic_ns - latest["received_monotonic_ns"]
    ) / 1_000_000
    interval_ns = latest["received_monotonic_ns"] - records[0]["received_monotonic_ns"]
    summary["observed_callback_hz"] = (
        (len(records) - 1) * 1_000_000_000 / interval_ns if interval_ns > 0 else None
    )
    name_scheme, ordered_names = recognized_joint_names(latest["name"])
    mapping_verified = name_scheme is not None
    summary["latest_joint_name_scheme"] = name_scheme
    summary["latest_name_mapping_verified"] = mapping_verified
    summary["name_mapping_basis"] = "explicit_message_names_not_physical_calibration"
    comparable = [
        record for record in records
        if record["positions_valid"] and record["name"] == latest["name"]
    ]
    if latest["positions_valid"]:
        indices = (
            [latest["name"].index(name) for name in ordered_names]
            if mapping_verified else list(range(14))
        )
        for output_index, source_index in enumerate(indices):
            angle = latest["position_rad"][source_index]
            values = [record["position_rad"][source_index] for record in comparable]
            velocity = latest["velocity_rad_s"]
            effort = latest["effort_raw"]
            summary["joint_table"].append({
                "arm": ("left" if output_index < 7 else "right")
                if mapping_verified else "unverified",
                "joint_number": output_index % 7 + 1 if mapping_verified else None,
                "message_index": source_index,
                "name": latest["name"][source_index]
                if len(latest["name"]) == 14 else None,
                "position_rad": angle,
                "position_deg": math.degrees(angle),
                "velocity_rad_s": velocity[source_index] if len(velocity) == 14 else None,
                "effort_raw": effort[source_index] if len(effort) == 14 else None,
                "observed_position_range_rad": max(values) - min(values)
                if values else None,
            })

    qualified = (
        latest["positions_valid"]
        and mapping_verified
        and summary["distinct_source_timestamps"] >= 2
        and summary["source_timestamp_regressions"] == 0
        and summary["invalid_position_samples"] == 0
        and summary["invalid_source_stamp_samples"] == 0
        and summary["unrecognized_name_samples"] == 0
        and summary["name_layout_changes"] == 0
        and summary["last_callback_age_ms"] <= 1000
        and not callback_errors
    )
    summary["read_result"] = "updated_feedback_received" if qualified else "needs_review"
    return summary


def verify_route(interface_name, locator_ip):
    ipaddress.IPv4Address(locator_ip)
    address_result = subprocess.run(
        ["/usr/sbin/ip", "-j", "-4", "address", "show", "dev", interface_name],
        check=True, capture_output=True, text=True, timeout=3,
    )
    addresses = json.loads(address_result.stdout)
    if not any(
        address.get("local") == locator_ip
        for interface in addresses
        for address in interface.get("addr_info", [])
    ):
        raise RuntimeError("Locator address is not configured on the requested interface")
    route_result = subprocess.run(
        ["/usr/sbin/ip", "-j", "-4", "route", "get", ROBOT_IP],
        check=True, capture_output=True, text=True, timeout=3,
    )
    routes = json.loads(route_result.stdout)
    if not routes or any(
        route.get("dev") != interface_name
        or route.get("prefsrc") != locator_ip
        or route.get("gateway") is not None
        for route in routes
    ):
        raise RuntimeError("Robot route is not a direct route through the requested interface")
    return routes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connect", action="store_true", help="Explicitly enable read-only DDS subscription")
    parser.add_argument("--interface", required=True)
    parser.add_argument("--locator-ip", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--sample-seconds", type=float, default=10.0)
    arguments = parser.parse_args()
    if not arguments.connect:
        parser.error("No connection made: --connect is required")
    if not math.isfinite(arguments.sample_seconds) or not 1 <= arguments.sample_seconds <= 15:
        parser.error("--sample-seconds must be between 1 and 15")
    routes = verify_route(arguments.interface, arguments.locator_ip)
    output_dir = arguments.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=False)
    log_dir = output_dir / "sdk_logs"
    log_dir.mkdir()
    os.environ.update({
        "LOCATOR_IP": arguments.locator_ip,
        "AORTA_DISCOVERY_URI": f"http://{ROBOT_IP}:2379",
        "PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION": "python",
        "DYLOG_log_dir": str(log_dir),
        "DYLOG_LOG_SIZE": "20000",
        "DYLOG_DEFAULT_LEVEL": "ERROR",
    })
    metadata = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "mode": "arm_feedback_subscription_only",
        "topic": TOPIC,
        "interface": arguments.interface,
        "locator_ip": arguments.locator_ip,
        "robot_ip": ROBOT_IP,
        "route": routes,
        "requested_sample_seconds": arguments.sample_seconds,
        "python": sys.executable,
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "command_publishers_created": 0,
        "service_clients_created": 0,
        "camera_subscriptions_created": 0,
    }
    (output_dir / "session.json").write_text(json.dumps(metadata, indent=2) + "\n")
    stop_requested = threading.Event()

    def request_stop(signum, frame):
        stop_requested.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    samples = ArmSamples()
    dds_module = None
    failure = None
    sample_started_ns = None
    try:
        from cosine_bus.agibotdds_py3 import agibotdds
        from sensor_msgs_pb.msg.JointState_pb2 import JointState

        dds_module = agibotdds
        metadata["dds_module"] = agibotdds.__file__
        if agibotdds.init(f"ag_arm_readonly_{os.getpid()}") is False:
            raise RuntimeError("DDS initialization reported failure")
        if stop_requested.is_set():
            raise RuntimeError("Interrupted before creating the subscription")
        node = agibotdds.Node(f"ag_arm_readonly_{os.getpid()}")
        if node.list_publisher or node.list_client or node.list_service:
            raise RuntimeError("Unexpected non-subscriber handles in the node")
        subscriber = node.create_subscriber(
            TOPIC, JointState, agibotdds.qos(depth=50), samples.receive,
        )
        if subscriber is None:
            raise RuntimeError("DDS subscriber creation failed")
        sample_started_ns = time.monotonic_ns()
        deadline_ns = sample_started_ns + int(arguments.sample_seconds * 1_000_000_000)
        print(f"READ ONLY: {TOPIC}; sampling {arguments.sample_seconds:g} seconds", flush=True)
        while time.monotonic_ns() < deadline_ns and not stop_requested.is_set():
            remaining_seconds = (deadline_ns - time.monotonic_ns()) / 1_000_000_000
            stop_requested.wait(max(0, min(0.05, remaining_seconds)))
    except Exception as error:
        failure = f"{type(error).__name__}: {error}"
    finally:
        records, callback_count, callback_errors = samples.finish()
        ended_monotonic_ns = time.monotonic_ns()
        summary = summarize(records, callback_count, callback_errors, ended_monotonic_ns)
        summary.update(metadata)
        summary["ended_at"] = datetime.now(timezone.utc).isoformat()
        summary["sample_elapsed_seconds"] = (
            (ended_monotonic_ns - sample_started_ns) / 1_000_000_000
            if sample_started_ns is not None else None
        )
        summary["interrupted"] = stop_requested.is_set()
        summary["failure"] = failure
        summary["cleanup"] = "pending" if dds_module is not None else "not_initialized"
        summary_path = output_dir / "summary.json"
        summary_path.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
        with (output_dir / "samples.jsonl").open("x") as sample_file:
            for record in records:
                sample_file.write(json.dumps(record, allow_nan=False) + "\n")
        print(f"RESULT: {summary['read_result']}; callbacks={callback_count}; {summary_path}", flush=True)
        if dds_module is not None:
            try:
                dds_module.shutdown()
                summary["cleanup"] = "dds_shutdown_returned"
            except Exception as error:
                summary["cleanup"] = f"{type(error).__name__}: {error}"
            summary_path.write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    return 0 if (
        summary["read_result"] == "updated_feedback_received"
        and failure is None and not stop_requested.is_set()
        and summary["cleanup"] == "dds_shutdown_returned"
    ) else 2


if __name__ == "__main__":
    raise SystemExit(main())
