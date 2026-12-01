#!/usr/bin/env python3
"""Capture four existing Gento H.264 topics over SSH; never configure hardware."""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
REMOTE = r'''
import base64, json, re, time
import rclpy
from rclpy.qos import qos_profile_sensor_data
from foxglove_msgs.msg import CompressedVideo
from sensor_msgs.msg import CameraInfo
from rosidl_runtime_py.convert import message_to_ordereddict
topics = {
    'head_left': '/camera/left_eye/image_h264',
    'head_right': '/camera/right_eye/image_h264',
    'wrist_left': '/camera/left_wrist/image_h264',
    'wrist_right': '/camera/right_wrist/image_h264',
}
rclpy.init(args=[])
node = rclpy.create_node('gento02_camera_capture', enable_rosout=False,
                         start_parameter_services=False)
buffers = {name: bytearray() for name in topics}
rows = {name: {'topic': topic, 'messages': 0, 'timestamps_ns': [], 'formats': [], 'access_units': []}
        for name, topic in topics.items()}
infos = {}
subscriptions = []
def receive(message, name):
    row = rows[name]
    row['messages'] += 1
    stamp = message.timestamp
    row['timestamps_ns'].append(stamp.sec * 1000000000 + stamp.nanosec)
    if message.format not in row['formats']:
        row['formats'].append(message.format)
    if len(buffers[name]) + len(message.data) <= 16 * 1024 * 1024:
        data = bytes(message.data)
        nal_types = [data[m.end()] & 31 for m in re.finditer(b'\x00\x00(?:\x00)?\x01', data)
                     if m.end() < len(data)]
        row['access_units'].append({'offset':len(buffers[name]), 'size':len(data),
                                    'timestamp_ns':row['timestamps_ns'][-1], 'idr':5 in nal_types})
        buffers[name].extend(data)
for name, topic in topics.items():
    subscriptions.append(node.create_subscription(
        CompressedVideo, topic, lambda message, key=name: receive(message, key),
        qos_profile_sensor_data))
try:
    start = time.monotonic()
    while time.monotonic() - start < 6:
        rclpy.spin_once(node, timeout_sec=0.05)
    graph = node.get_topic_names_and_types()
    info_topics = [name for name, types in graph
                   if name.startswith('/camera/') and 'sensor_msgs/msg/CameraInfo' in types]
    for topic in info_topics:
        subscriptions.append(node.create_subscription(
            CameraInfo, topic,
            lambda message, name=topic: infos.update({name: message_to_ordereddict(message)}),
            qos_profile_sensor_data))
    if info_topics:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            rclpy.spin_once(node, timeout_sec=0.05)
    for name, topic in topics.items():
        rows[name]['publishers'] = [
            {'node': p.node_name, 'namespace': p.node_namespace, 'type': p.topic_type}
            for p in node.get_publishers_info_by_topic(topic)]
        rows[name]['bytes'] = len(buffers[name])
        rows[name]['data_base64'] = base64.b64encode(buffers[name]).decode()
    print(json.dumps({'capture_seconds': time.monotonic()-start, 'views': rows,
                      'camera_info_topics': info_topics, 'camera_info': infos}))
finally:
    node.destroy_node()
    rclpy.shutdown()
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='user@10.252.54.98')
    parser.add_argument('--control-path')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists() and any(output.iterdir()):
        raise SystemExit('Use a new empty output directory')
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise SystemExit('ffmpeg is required to decode the captured streams')
    ssh = ['ssh', '-o', 'StrictHostKeyChecking=yes', '-o',
           'UserKnownHostsFile=' + str(ROOT/'config/ssh_known_hosts')]
    if args.control_path:
        ssh += ['-S', args.control_path, '-o', 'BatchMode=yes']
    command = ('source /opt/ros/jazzy/setup.bash\n'
               'source /etc/apex/module-runtime.env\npython3 -')
    ssh += [args.host, 'bash -lc ' + shlex.quote(command)]
    result = subprocess.run(ssh, input=REMOTE, capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise SystemExit(result.stderr[-4000:])
    report = json.loads(result.stdout)
    output.mkdir(parents=True, exist_ok=True)
    (output/'reader_stderr.log').write_text(result.stderr)
    for name, row in report['views'].items():
        data = base64.b64decode(row.pop('data_base64'))
        stream = output/(name+'.h264')
        stream.write_bytes(data)
        row['stream_file'] = stream.name
        row['sha256'] = hashlib.sha256(data).hexdigest()
        stamps = row['timestamps_ns']
        row['distinct_source_timestamps'] = len(set(stamps))
        row['source_timestamps_nondecreasing'] = all(b >= a for a,b in zip(stamps,stamps[1:]))
        image = output/(name+'.jpg')
        decode = subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-f', 'h264',
                                 '-i', str(stream), '-frames:v', '1', '-q:v', '2', str(image)],
                                capture_output=True, text=True, timeout=20)
        row['image_decoded'] = decode.returncode == 0 and image.is_file() and image.stat().st_size > 0
        row['image_file'] = image.name if row['image_decoded'] else None
        row['decoder_log'] = name + '_decoder.log'
        (output/row['decoder_log']).write_text(decode.stderr)
    report.update(captured_at_utc=datetime.now(timezone.utc).isoformat(),
                  source_host=args.host, scope='existing_camera_topics_only',
                  motion_commands_sent=0, configuration_changes=0)
    report['ok'] = all(row['image_decoded'] and row['distinct_source_timestamps'] > 1
                       for row in report['views'].values())
    (output/'manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps({'ok': report['ok'], 'output': str(output),
                      'views': {k: {'messages':v['messages'], 'bytes':v['bytes'],
                                    'image_decoded':v['image_decoded']}
                                for k,v in report['views'].items()},
                      'camera_info_topics': report['camera_info_topics']}, ensure_ascii=False))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
