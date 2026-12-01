"""Bounded current H.264 GOPs with source timestamps, independent of motion."""
import base64
import re
import threading
import time

from .control import ControlError, require

CAMERAS = {
    'head_left': '/camera/left_eye/image_h264',
    'head_right': '/camera/right_eye/image_h264',
    'wrist_left': '/camera/left_wrist/image_h264',
    'wrist_right': '/camera/right_wrist/image_h264',
}


class CameraCache:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.frames = {name: [] for name in CAMERAS}
        self.received = {}
        self.last_stamp = {}
        self.parameters = {name: {} for name in CAMERAS}

    def ingest(self, camera, payload, stamp_ns, *, source_age_s, format='h264'):
        require(camera in CAMERAS, 'invalid_camera', 'Unknown camera')
        with self.lock:
            if format != 'h264' or not 0 <= source_age_s <= .5 or not payload:
                self.frames[camera] = []
                return
            previous = self.last_stamp.get(camera)
            if previous is not None and stamp_ns <= previous:
                self.frames[camera] = []
                self.last_stamp[camera] = stamp_ns
                return
            if previous is not None and stamp_ns - previous > 100_000_000:
                self.frames[camera] = []
            self.last_stamp[camera] = stamp_ns
            matches = list(re.finditer(b'\x00\x00(?:\x00)?\x01', payload))
            types = set()
            for index, match in enumerate(matches):
                if match.end() >= len(payload):
                    continue
                kind = payload[match.end()] & 31
                types.add(kind)
                if kind in (7, 8):
                    end = matches[index+1].start() if index+1 < len(matches) else len(payload)
                    self.parameters[camera][kind] = payload[match.start():end]
            if 5 in types:
                params = self.parameters[camera]
                if not {7, 8} <= params.keys():
                    self.frames[camera] = []
                    return
                prefix = b''.join(params[k] for k in (7, 8) if k not in types)
                self.frames[camera] = []
                payload = prefix + payload
            elif not self.frames[camera]:
                return
            row = {'payload': payload, 'timestamp_ns': stamp_ns}
            self.frames[camera].append(row)
            if len(self.frames[camera]) > 100 or sum(len(f['payload']) for f in self.frames[camera]) > 8*1024*1024:
                self.frames[camera] = []
                return
            self.received[camera] = (self.clock(), source_age_s)

    def snapshot(self, cameras, *, include_data=True):
        require(isinstance(cameras, list) and cameras and len(cameras) <= 4
                and len(set(cameras)) == len(cameras) and all(c in CAMERAS for c in cameras),
                'invalid_camera', 'Choose distinct head_left/head_right/wrist_left/wrist_right')
        with self.lock:
            result = {}
            for name in cameras:
                rows = self.frames[name]
                received, source_age = self.received.get(name, (-1e9, 1e9))
                age = max(0, self.clock()-received) + source_age
                ready = bool(rows) and age <= .5
                if include_data and not ready:
                    raise ControlError('camera_stale', 'No fresh complete H.264 GOP for ' + name)
                row = {'topic': CAMERAS[name], 'ready': ready, 'age_s': age,
                       'format': 'h264', 'access_units': [], 'bytes': 0}
                if rows:
                    row['timestamp_ns'] = rows[-1]['timestamp_ns']
                if include_data:
                    for frame in rows:
                        row['access_units'].append({'offset': row['bytes'],
                            'size': len(frame['payload']), 'timestamp_ns': frame['timestamp_ns']})
                        row['bytes'] += len(frame['payload'])
                    row['data_base64'] = base64.b64encode(b''.join(f['payload'] for f in rows)).decode()
                result[name] = row
            return result
