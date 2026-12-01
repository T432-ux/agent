"""Fetch fresh official H.264 frames and save exact decoded source artifacts."""
from datetime import datetime, timezone
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.parse
import urllib.request
import uuid

from gpt_g1.agent_contracts import AgentError
from .camera_cache import CAMERAS

ROOT = Path(__file__).resolve().parents[1]


class CameraClient:
    def __init__(self, url=None, token_file=None):
        self.url = (url or os.environ.get('GENTO_CAMERA_URL', 'http://127.0.0.1:18766')).rstrip('/')
        path = token_file or os.environ.get('GENTO_BRIDGE_TOKEN_FILE', ROOT / '.runtime/bridge-token')
        self.token = Path(path).read_text().strip()
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.calibration = json.loads((ROOT / 'config/calibration/index.json').read_text())

    def request(self, path):
        before = time.monotonic()
        request = urllib.request.Request(self.url+path, headers={'Authorization': 'Bearer ' + self.token})
        try:
            with self.http.open(request, timeout=3) as response:
                data = response.read(48*1024*1024 + 1)
            if len(data) > 48*1024*1024:
                raise ValueError('Camera response exceeds limit')
            result = json.loads(data)
        except (OSError, ValueError) as exc:
            raise AgentError('camera_unavailable', 'Camera reader unavailable; run connect.sh vision-start') from exc
        if not result['ok']:
            raise AgentError(result['error']['code'], result['error']['message'])
        for view in result['views'].values():
            view['age_s'] += time.monotonic() - before
        return result['views']

    def status(self):
        return self.request('/status')

    def save_frame(self, camera, directory):
        if camera not in CAMERAS:
            raise AgentError('invalid_camera', 'Choose ' + ', '.join(CAMERAS))
        views = self.request('/frames?' + urllib.parse.urlencode({'camera': camera}))
        return self.decode_frame(camera, views[camera], directory)

    def decode_frame(self, camera, view, directory, *, frame_index=None):
        began = time.monotonic()
        data = base64.b64decode(view['data_base64'], validate=True)
        if len(data) != view['bytes'] or not data or len(data) > 8*1024*1024:
            raise AgentError('invalid_video', 'Invalid H.264 snapshot size')
        directory = Path(directory) / (camera + '_' + uuid.uuid4().hex)
        directory.mkdir(parents=True)
        stream = directory / 'source.h264'
        stream.write_bytes(data)
        units = {u['offset']: u for u in view['access_units']}
        try:
            probe = subprocess.run(['ffprobe', '-v', 'error', '-f', 'h264', '-show_frames',
                '-select_streams', 'v:0', '-show_entries', 'frame=pkt_pos,width,height', '-of', 'json', str(stream)],
                capture_output=True, text=True, timeout=3, check=True)
            frames = json.loads(probe.stdout)['frames']
            if not frames or probe.stderr.strip():
                raise ValueError('Incomplete H.264 GOP')
            for frame in frames:
                frame['source'] = units[int(frame['pkt_pos'])]
            index = frame_index if frame_index is not None else max(range(len(frames)), key=lambda i: frames[i]['source']['timestamp_ns'])
            selected = frames[index]
            image = directory / 'frame.jpg'
            subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-xerror', '-f', 'h264',
                '-i', str(stream), '-vf', f'select=eq(n\\,{index})', '-frames:v', '1', '-q:v', '2', str(image)],
                capture_output=True, timeout=3, check=True)
        except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as exc:
            raise AgentError('camera_decode_failed', 'Cannot decode and bind a frame to its source timestamp') from exc
        age = view['age_s'] + time.monotonic()-began + (view['timestamp_ns']-selected['source']['timestamp_ns'])/1e9
        if not 0 <= age <= 2:
            raise AgentError('camera_stale', 'Decoded frame is too old to use as a current observation')
        intrinsic = self.calibration['views'][camera]
        result = {'camera': camera, 'topic': view['topic'], 'frame_id': intrinsic['frame_id'],
            'captured_at_utc': datetime.now(timezone.utc).isoformat(),
            'source_timestamp_ns': selected['source']['timestamp_ns'], 'age_s_at_return': age,
            'width': selected['width'], 'height': selected['height'],
            'artifact': str(image.resolve()), 'view_artifact': str(image.resolve()),
            'source_artifact': str(stream.resolve()), 'source_sha256': hashlib.sha256(data).hexdigest(),
            'image_sha256': hashlib.sha256(image.read_bytes()).hexdigest(),
            'source_frame_index': index, 'source_packet_offset': int(selected['pkt_pos']),
            'intrinsics_source': 'device EEPROM', 'image_space': 'official delivered H.264 view; distortion retained',
            'calibration_index': str(ROOT / 'config/calibration/index.json'),
            'camera_to_robot_extrinsics_verified': False, 'depth_verified': False}
        (directory / 'metadata.json').write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
        return result
