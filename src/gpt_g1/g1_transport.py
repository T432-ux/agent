"""Long-lived native DDS/image transport. Construction never connects.

open() defaults to observation only, creates no actuator publishers/clients and
never switches modes or resets. Command methods require a separately constructed
command-enabled transport, not exposed by the read-only CLI.
"""
from __future__ import annotations

import importlib
from collections import deque
import os
from pathlib import Path
import threading
import uuid

from .agent_contracts import AgentError
from .g1_feedback import FeedbackCache

TOPICS = {
    "arms": ("/hal/arm_joint_state", "sensor_msgs_pb.msg.JointState_pb2", "JointState"),
    "motion": ("/wbc/motion_control_status", "genie_msgs_pb.msg.MotionControlStatus_pb2", "MotionControlStatus"),
    "body": ("/hal/whole_body_status", "genie_msgs_pb.msg.WholeBodyStatus_pb2", "WholeBodyStatus"),
    "left": ("/hal/left_ee_data", "genie_msgs_pb.msg.EndState_pb2", "EndState"),
    "right": ("/hal/right_ee_data", "genie_msgs_pb.msg.EndState_pb2", "EndState"),
    "head": ("/hal/neck_state", "genie_msgs_pb.msg.HeadState_pb2", "HeadState"),
    "waist": ("/hal/waist_state", "genie_msgs_pb.msg.WaistState_pb2", "WaistState"),
}


class NativeG1Transport:
    _process_lock = threading.Lock()

    def __init__(self, config: dict, cache: FeedbackCache, log_dir: Path, *, commands_enabled=False,
                 dds=None, image_bus=None):
        self.config, self.cache, self.log_dir = config, cache, Path(log_dir)
        from .g1_rgbd import configured_pairing_policies, configured_stream_geometry
        self.rgbd_pairing_policies = configured_pairing_policies(config)
        self.rgbd_stream_geometry = configured_stream_geometry(config)
        if type(commands_enabled) is not bool:
            raise AgentError("invalid_capability", "commands_enabled must be an explicit boolean")
        self.commands_enabled = commands_enabled
        self._dds, self._image_bus = dds, image_bus
        self._subscriptions, self._publishers, self._receivers = [], {}, {}
        self._stop = threading.Event()
        self._opened = False
        self._owner = None
        self._image_thread = None
        self._state_thread = None
        self._poll_subscriptions = []
        self._env_before = {}
        self._owns_lock = False
        self.publisher_count = self.command_count = 0
        self.frames, self._frame_lock = {}, threading.Lock()
        self._frame_history = {}
        self.polling_stats = {'maximum_cycle_s':0.,'topics':{}}

    @property
    def can_command(self):
        return self.commands_enabled and self._opened

    def open(self, *, cameras=True):
        if self._opened:
            return
        if not self._process_lock.acquire(blocking=False):
            raise AgentError("transport_in_use", "A native DDS session already exists in this process")
        self._owns_lock = True
        self._stop.clear()
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            environment = {"LOCATOR_IP": self.config["locator_ip"],
                           "AORTA_DISCOVERY_URI": self.config["discovery_uri"],
                           "AORTA_NETWORK_CHECK_TIMEOUT": "5", "DYLOG_log_dir": str(self.log_dir.resolve()),
                           "DYLOG_DEFAULT_LEVEL": "ERROR"}
            self._env_before = {k: os.environ.get(k) for k in environment}
            os.environ.update(environment)
            if self._dds is None:
                from cosine_bus.agibotdds_py3 import agibotdds
                self._dds = agibotdds
            name = "g1_persistent_" + uuid.uuid4().hex[:10]
            self._dds.init(name)
            self._opened = True
            self._node = self._dds.Node(name)
            state_topics = dict(TOPICS)
            if self.config.get("capture_arm_force", False):
                state_topics.update({f"{side}_arm_data": (f"/hal/{side}_arm_data", "genie_msgs_pb.msg.ArmState_pb2", "ArmState")
                                     for side in ("left", "right")})
            for key, (topic, module, cls_name) in state_topics.items():
                cls = getattr(importlib.import_module(module), cls_name)
                native = getattr(self._dds, "_AGIBOTDDS", None)
                if native is None:
                    # Injected DDS adapters own their callback lifecycle.
                    self._subscriptions.append(self._node.create_subscriber(
                        topic, cls, self._dds.qos(depth=5), self._callback(key, cls), raw=True))
                else:
                    # Poll the pinned SDK's nonblocking receive primitive. Its
                    # foreign C->Python callbacks can deadlock during deletion;
                    # this owner thread can be joined before native teardown.
                    qos = self._dds.qos(depth=5)
                    self._node.register_message(cls.DESCRIPTOR.file)
                    handle = native.PyNode_create_subscriber(self._node.node, topic, cls.DESCRIPTOR.full_name, qos.QoS)
                    if handle is None:
                        raise AgentError("subscription_failed", topic)
                    self._node.list_subscriber.append(handle)
                    self._poll_subscriptions.append((key, handle, self._callback(key, cls), qos))
            if self._poll_subscriptions:
                self._state_thread = threading.Thread(target=self._poll_states, name="g1-state-cache", daemon=True)
                self._state_thread.start()
            if cameras:
                if self._image_bus is None:
                    import cosine_bus
                    self._image_bus = cosine_bus
                for key, topic in self.config.get("camera_topics", {}).items():
                    self._receivers[key] = self._image_bus.image_subscriber(
                        topic, self._image_bus.QosReliability.BEST_EFFORT, 8)
                self._image_thread = threading.Thread(target=self._images, name="g1-image-cache", daemon=True)
                self._image_thread.start()
        except BaseException:
            self.close()
            raise

    def _callback(self, key, cls):
        def receive(payload):
            try:
                from google.protobuf.json_format import MessageToDict
                message = cls()
                message.ParseFromString(payload)
                self.cache.ingest(key, MessageToDict(message, preserving_proto_field_name=True))
            except Exception as exc:
                self.cache.errors.append({"topic": key, "error": type(exc).__name__})
        return receive

    def _poll_states(self):
        native = self._dds._AGIBOTDDS
        while not self._stop.is_set():
            cycle_start=self.cache.clock()
            for key, handle, receive, _qos in self._poll_subscriptions:
                info=self.polling_stats['topics'].setdefault(key,{'packets':0,'maximum_native_read_s':0.,'last_packet_received_s':None})
                try:
                    # This SDK call dequeues one packet, not the latest packet.
                    # Drain bursts before sleeping so 200 Hz feedback does not
                    # accumulate behind the 5 ms loop plus decoding time. Bound
                    # each topic's work to preserve fairness and prompt shutdown.
                    for _ in range(64):
                        if self._stop.is_set():
                            break
                        read_start=self.cache.clock()
                        payload = native.PySubscriber_subscribe(handle, False)
                        info['maximum_native_read_s']=max(info['maximum_native_read_s'],self.cache.clock()-read_start)
                        if not payload:
                            break
                        receive(payload)
                        info['packets']+=1
                        info['last_packet_received_s']=self.cache.clock()
                except Exception as exc:
                    self.cache.errors.append({"topic": key, "error": type(exc).__name__})
            self.polling_stats['maximum_cycle_s']=max(self.polling_stats['maximum_cycle_s'],self.cache.clock()-cycle_start)
            self.polling_stats['last_cycle_end_s']=self.cache.clock()
            self._stop.wait(.005)

    def _images(self):
        while not self._stop.is_set():
            for key, receiver in self._receivers.items():
                try:
                    packet = receiver.read_latest_frame()
                    if packet is None or packet.type != self._image_bus.PacketType.IMAGE:
                        continue
                    identity = tuple(getattr(packet, n, None) for n in ("sequence_number", "send_timestamp", "source_timestamp"))
                    with self._frame_lock:
                        previous = self.frames.get(key)
                        if previous and previous["packet_identity"] == identity:
                            continue
                    payload = packet.get_image_data()
                    payload = payload.tobytes() if hasattr(payload, "tobytes") else bytes(payload)
                    def enum(value):
                        return getattr(value, "name", str(value).rsplit(".", 1)[-1])
                    row = {"packet_identity": identity, "received_monotonic_s": self.cache.clock(),
                           "width": int(packet.image_width), "height": int(packet.image_height),
                           "encoding": enum(packet.encoding_format), "color_format": enum(packet.color_format),
                           "source_timestamp_raw": getattr(packet, "source_timestamp", None),
                           "source_clock_unit": "unverified_native", "clock_sync_verified": False,
                           "frame_count": previous["frame_count"] + 1 if previous else 1, "payload": payload}
                    with self._frame_lock:
                        self.frames[key] = row
                        self._frame_history.setdefault(key, deque(maxlen=12)).append(row)
                except Exception as exc:
                    self.cache.errors.append({"camera": key, "error": type(exc).__name__})
            self._stop.wait(.01)

    def camera_frames(self):
        with self._frame_lock:
            return {key: dict(row) for key, row in self.frames.items()}

    def camera_frame_history(self):
        """Bounded native packets for matching color/depth source identities."""
        with self._frame_lock:
            return {key: list(rows) for key, rows in self._frame_history.items()}

    def bind_owner(self):
        if self._owner is not None and self._owner != threading.get_ident():
            raise AgentError("owner_conflict", "Commands already belong to another thread")
        self._owner = threading.get_ident()

    def prepare_commands(self):
        """Create native-control publishers before accepting the first action."""
        if not self.can_command:
            raise AgentError("read_only", "Transport has no command capability")
        endpoints = [
            ("/wbc/joint_position_control", "genie_msgs_pb.msg.JointPositionControl_pb2", "JointPositionControl"),
            ("/wbc/motion_stop", "genie_msgs_pb.msg.MotionStop_pb2", "MotionStop"),
            ("/wbc/set_control_mode", "genie_msgs_pb.msg.SetControlMode_pb2", "SetControlMode"),
            *[(f"/wbc/{side}_ee_command", "sensor_msgs_pb.msg.JointState_pb2", "JointState") for side in ("left", "right")],
        ]
        for topic, module, cls_name in endpoints:
            if topic not in self._publishers:
                cls = getattr(importlib.import_module(module), cls_name)
                self._publishers[topic] = self._node.create_publisher(topic, cls, self._dds.qos(depth=1))
                self.publisher_count += 1
        self._stop.wait(.2)

    def _publish(self, topic, module, cls_name, values):
        if not self.can_command:
            raise AgentError("read_only", "Transport has no command capability")
        if self._owner != threading.get_ident():
            raise AgentError("owner_conflict", "Wrong command thread")
        cls = getattr(importlib.import_module(module), cls_name)
        if topic not in self._publishers:
            self._publishers[topic] = self._node.create_publisher(topic, cls, self._dds.qos(depth=1))
            self.publisher_count += 1
        message = cls(**values)
        if hasattr(message, "header"):
            message.header.frame_id = "base_link"
        result = self._publishers[topic].publish(message)
        self.command_count += 1
        if result is not None and (type(result) is not int or result not in (0, 1)):
            raise AgentError("publish_failed", "DDS publish did not return an accepted transport result")
        return result

    def arm_target(self, side, positions, lifetime=.15):
        if side not in ("left", "right"):
            raise AgentError("invalid_part", side)
        from .agent_contracts import number
        if len(positions) != 7:
            raise AgentError("invalid_target", "Seven joint positions required")
        values = [number(v, "joint position rad", -7, 7) for v in positions]
        return self._publish("/wbc/joint_position_control", "genie_msgs_pb.msg.JointPositionControl_pb2", "JointPositionControl",
                             {"lifetime": number(lifetime, "lifetime", .02, .2), "control_group": 4 if side == "left" else 8,
                              f"{side}_arm_joint_positions": values})

    def gripper_target(self, side, target):
        if side not in ("left", "right"):
            raise AgentError("invalid_part", side)
        from .agent_contracts import number
        return self._publish(f"/wbc/{side}_ee_command", "sensor_msgs_pb.msg.JointState_pb2", "JointState",
                             {"position": [number(target, "normalized target", 0, 1)]})

    def motion_stop(self):
        return self._publish("/wbc/motion_stop", "genie_msgs_pb.msg.MotionStop_pb2", "MotionStop", {"input_type": 54})

    def motion_resume(self):
        return self._publish("/wbc/set_control_mode", "genie_msgs_pb.msg.SetControlMode_pb2", "SetControlMode",
                             {"input_type": 54, "control_mode": 1})

    def close(self):
        self._stop.set()
        if self._state_thread:
            self._state_thread.join(timeout=2)
            if self._state_thread.is_alive():
                raise AgentError("shutdown_timeout", "State reader has not stopped; native session retained")
        if self._image_thread:
            self._image_thread.join(timeout=2)
            if self._image_thread.is_alive():
                raise AgentError("shutdown_timeout", "Camera receiver has not stopped; native session retained")
        self._receivers.clear()
        self._subscriptions.clear()
        self._publishers.clear()
        # The pinned DDS Node owns native handles and C callback references.
        # Dropping Python Subscriber wrappers does not unsubscribe. Drain them
        # before global shutdown, which can otherwise wait on live callbacks.
        node = getattr(self, "_node", None)
        native = getattr(self._dds, "_AGIBOTDDS", None)
        if node is not None and native is not None:
            for attr, delete in (("list_subscriber", native.delete_PySubscriber),
                                 ("list_publisher", native.delete_PyPublisher)):
                handles = getattr(node, attr)
                while handles:
                    delete(handles[-1])
                    handles.pop()
            node.subs.clear()
            node.callbacks.clear()
            self._node = None
            del node
        self._poll_subscriptions.clear()
        if self._opened:
            self._dds.shutdown()
            self._opened = False
        for key, value in self._env_before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._env_before.clear()
        # close() never publishes a stop, mode, reset or gripper command.
        if self._owns_lock:
            self._process_lock.release()
            self._owns_lock = False
