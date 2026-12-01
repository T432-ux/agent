#!/usr/bin/env python3
"""Save head and hand camera images using image subscriptions only."""

from __future__ import annotations

import argparse
from collections import deque
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
import signal
import sys
import threading
import time


CAMERA_TOPICS = {
    "head": "/camera/head_color",
    "hand_left": "/camera/hand_left_color",
    "hand_right": "/camera/hand_right_color",
}


def enum_name(value):
    return getattr(value, "name", str(value).rsplit(".", 1)[-1])


def packet_metadata(packet):
    metadata = {
        "observed_wall_ns": time.time_ns(),
        "observed_monotonic_ns": time.monotonic_ns(),
        "width": int(packet.image_width),
        "height": int(packet.image_height),
        "encoding": enum_name(packet.encoding_format),
        "color_format": enum_name(packet.color_format),
    }
    for name in ("sequence_number", "send_timestamp", "recv_timestamp", "source_timestamp", "bit_depth"):
        value = getattr(packet, name, None)
        metadata[name] = int(value) if value is not None else None
    return metadata


def decode_rgb(payload, metadata):
    from PIL import Image

    width, height = metadata["width"], metadata["height"]
    if width <= 0 or height <= 0 or width * height > 24_000_000:
        raise ValueError("Invalid or unexpectedly large image dimensions")
    encoding = metadata["encoding"]
    if encoding in ("JPEG", "PNG"):
        with Image.open(BytesIO(payload)) as source:
            if source.format != encoding or source.size != (width, height):
                raise ValueError("Encoded image format or dimensions disagree with packet metadata")
            return source.convert("RGB")
    if encoding != "UNCOMPRESSED":
        raise ValueError(f"Unsupported encoding: {encoding}")
    color_format = metadata["color_format"]
    raw_mode = {
        "RGB": "RGB", "RS2_FORMAT_RGB8": "RGB",
        "BGR": "BGR", "RS2_FORMAT_BGR8": "BGR",
    }.get(color_format)
    if raw_mode is None or len(payload) != width * height * 3:
        raise ValueError(f"Unsupported raw color format or payload length: {color_format}")
    return Image.frombytes("RGB", (width, height), payload, "raw", raw_mode)


class CameraCapture:
    def __init__(self):
        self.latest = None
        self.payload = None
        self.identity = None
        self.changes = 0
        self.polls_with_image = 0
        self.history = deque(maxlen=1000)
        self.errors = deque(maxlen=10)

    def receive(self, packet):
        self.polls_with_image += 1
        metadata = packet_metadata(packet)
        identity = tuple(metadata[name] for name in ("sequence_number", "send_timestamp", "source_timestamp"))
        identity_available = any(value is not None and value > 0 for value in identity)
        if identity_available and self.identity == identity:
            return
        image_data = packet.get_image_data()
        if image_data is None:
            raise ValueError("Image packet has no payload")
        payload = image_data.tobytes() if hasattr(image_data, "tobytes") else bytes(image_data)
        payload_hash = hashlib.sha256(payload).hexdigest()
        if not identity_available:
            identity = ("payload_only_not_proof_of_new_frame", payload_hash)
            if self.identity == identity:
                return
        metadata["packet_identity_available"] = identity_available
        metadata["payload_sha256"] = payload_hash
        metadata["payload_bytes"] = len(payload)
        self.changes += 1
        self.identity = identity
        self.latest = metadata
        self.payload = payload
        self.history.append(metadata)

    def save(self, output_dir, name, ended_monotonic_ns):
        history = list(self.history)
        result = {
            "topic": CAMERA_TOPICS[name],
            "image_saved": False,
            "observed_identity_changes": self.changes,
            "polls_with_image": self.polls_with_image,
            "distinct_sequence_numbers": len({item["sequence_number"] for item in history}),
            "distinct_send_timestamps": len({item["send_timestamp"] for item in history}),
            "clock_sync_verified": False,
            "latest": self.latest,
            "errors": list(self.errors),
        }
        if self.latest is None:
            return result
        result["last_observed_identity_change_age_ms"] = (
            ended_monotonic_ns - self.latest["observed_monotonic_ns"]
        ) / 1_000_000
        result["update_evidence"] = (
            "multiple_packet_identities_observed"
            if self.changes >= 2 and self.latest["packet_identity_available"]
            else "not_verified"
        )
        raw_suffix = {"JPEG": ".jpg", "PNG": ".png"}.get(self.latest["encoding"], ".bin")
        raw_path = output_dir / f"{name}_payload{raw_suffix}"
        raw_path.write_bytes(self.payload)
        result["raw_payload_file"] = raw_path.name
        with (output_dir / f"{name}_packets.jsonl").open("x") as packet_file:
            for item in history:
                packet_file.write(json.dumps(item, allow_nan=False) + "\n")
        try:
            image = decode_rgb(self.payload, self.latest)
            image_path = output_dir / f"{name}.png"
            image.save(image_path)
            result.update({
                "image_saved": True,
                "image_file": image_path.name,
                "saved_image_mode": image.mode,
                "saved_image_size": list(image.size),
                "image_sha256": hashlib.sha256(image_path.read_bytes()).hexdigest(),
            })
            image.close()
        except Exception as error:
            result["decode_error"] = f"{type(error).__name__}: {error}"
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connect", action="store_true")
    parser.add_argument("--interface", required=True)
    parser.add_argument("--locator-ip", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--sample-seconds", type=float, default=10.0)
    arguments = parser.parse_args()
    if not arguments.connect:
        parser.error("No connection made: --connect is required")
    if not math.isfinite(arguments.sample_seconds) or not 1 <= arguments.sample_seconds <= 15:
        parser.error("--sample-seconds must be between 1 and 15")
    script_dir = Path(__file__).resolve().parent
    sys.path.insert(0, str(script_dir))
    from read_arm_state import verify_route

    routes = verify_route(arguments.interface, arguments.locator_ip)
    output_dir = arguments.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=False)
    log_dir = output_dir / "sdk_logs"
    log_dir.mkdir()
    os.environ.update({
        "LOCATOR_IP": arguments.locator_ip,
        "AORTA_DISCOVERY_URI": "http://10.42.0.101:2379",
        "AORTA_NETWORK_CHECK_TIMEOUT": "5",
        "PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION": "python",
        "DYLOG_log_dir": str(log_dir),
        "DYLOG_LOG_SIZE": "20000",
        "DYLOG_DEFAULT_LEVEL": "ERROR",
    })
    manifest = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "mode": "three_color_image_subscriptions_only",
        "camera_topics": CAMERA_TOPICS,
        "interface": arguments.interface,
        "locator_ip": arguments.locator_ip,
        "robot_ip": "10.42.0.101",
        "route": routes,
        "requested_sample_seconds": arguments.sample_seconds,
        "python": sys.executable,
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "route_helper_sha256": hashlib.sha256((script_dir / "read_arm_state.py").read_bytes()).hexdigest(),
        "command_publishers_created": 0,
        "service_clients_created": 0,
        "joint_subscriptions_created": 0,
        "ee_subscriptions_created": 0,
        "clock_sync_verified": False,
        "joint_time_pairing_performed": False,
        "selection_method": "latest independently observed packet per camera in one bounded window",
    }
    (output_dir / "session.json").write_text(json.dumps(manifest, indent=2) + "\n")
    captures = {name: CameraCapture() for name in CAMERA_TOPICS}
    receivers = {}
    stop_requested = threading.Event()

    def request_stop(signum, frame):
        stop_requested.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    failure = None
    sample_started_ns = None
    try:
        import cosine_bus

        manifest["image_bus_module"] = cosine_bus.__file__
        for name, topic in CAMERA_TOPICS.items():
            if stop_requested.is_set():
                raise RuntimeError("Interrupted before creating all image subscriptions")
            receivers[name] = cosine_bus.image_subscriber(topic, cosine_bus.QosReliability.BEST_EFFORT, 8)
        sample_started_ns = time.monotonic_ns()
        deadline_ns = sample_started_ns + int(arguments.sample_seconds * 1_000_000_000)
        print(f"READ ONLY: head, hand_left, hand_right; {arguments.sample_seconds:g} seconds", flush=True)
        while time.monotonic_ns() < deadline_ns and not stop_requested.is_set():
            for name in CAMERA_TOPICS:
                try:
                    packet = receivers[name].read_latest_frame()
                    if packet is not None and packet.type == cosine_bus.PacketType.IMAGE:
                        captures[name].receive(packet)
                except Exception as error:
                    captures[name].errors.append(f"{type(error).__name__}: {error}")
            stop_requested.wait(0.02)
    except Exception as error:
        failure = f"{type(error).__name__}: {error}"
    finally:
        ended_monotonic_ns = time.monotonic_ns()
        manifest["ended_at"] = datetime.now(timezone.utc).isoformat()
        manifest["sample_elapsed_seconds"] = (
            (ended_monotonic_ns - sample_started_ns) / 1_000_000_000
            if sample_started_ns is not None else None
        )
        manifest["failure"] = failure
        manifest["interrupted"] = stop_requested.is_set()
        manifest["cleanup"] = "pending"
        manifest["cameras"] = {
            name: capture.save(output_dir, name, ended_monotonic_ns)
            for name, capture in captures.items()
        }
        manifest["all_three_images_saved"] = all(result["image_saved"] for result in manifest["cameras"].values())
        manifest_path = output_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n")
        print(f"RESULT: all_three_images_saved={manifest['all_three_images_saved']}; {manifest_path}", flush=True)
        receivers.clear()
        manifest["cleanup"] = "image_subscriber_references_released"
        manifest_path.write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n")
    return 0 if manifest["all_three_images_saved"] and failure is None and not stop_requested.is_set() else 2


if __name__ == "__main__":
    raise SystemExit(main())
