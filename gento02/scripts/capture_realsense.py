#!/usr/bin/env python3
"""Capture local USB RGB-D by serial using the robot's official installed SDK."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shlex
import subprocess
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]


def finalize_capture(directory, serial, *, elapsed_since_capture_start_s):
    """Validate source artifacts, retain per-frame calibration, and convert units."""
    import cv2
    import numpy as np

    metadata = json.loads((directory / 'metadata.json').read_text())
    if metadata['serial'] != serial:
        raise ValueError('Returned RGB-D serial differs from the selected device')
    color_k = metadata['color_intrinsics']
    depth_k = metadata['raw_depth_intrinsics']
    if metadata['aligned_depth_intrinsics'] != color_k:
        raise ValueError('Aligned depth profile differs from this device color profile')
    shape = (color_k['height'], color_k['width'])
    expected = {'color.rgb': shape[0]*shape[1]*3,
                'depth_raw.z16': depth_k['height']*depth_k['width']*2,
                'depth_aligned.z16': shape[0]*shape[1]*2}
    for name, size in expected.items():
        if (directory / name).stat().st_size != size:
            raise ValueError('Truncated RGB-D artifact: ' + name)
    scale = metadata['depth_scale_m_per_unit']
    if not 0 < scale < .01:
        raise ValueError('Invalid official depth scale')
    if not 0 <= metadata['pair_delta_ms'] <= 40:
        raise ValueError('RGB-D source frames are too far apart')
    age_upper = metadata['oldest_frame_age_s_at_capture'] + elapsed_since_capture_start_s
    if not 0 <= age_upper <= 8:
        raise ValueError('RGB-D capture no longer fresh enough for an observation')
    color = np.frombuffer((directory / 'color.rgb').read_bytes(), np.uint8).reshape(*shape, 3)
    depth = np.frombuffer((directory / 'depth_aligned.z16').read_bytes(), '<u2').reshape(shape)
    meters = depth.astype(np.float32)*scale
    meters[depth == 0] = np.nan
    if not np.any(np.isfinite(meters)):
        raise ValueError('No valid depth pixels')
    np.save(directory / 'depth_aligned_m.npy', meters)
    if not cv2.imwrite(str(directory / 'color.jpg'), cv2.cvtColor(color, cv2.COLOR_RGB2BGR)):
        raise OSError('Could not save color image')
    preview = cv2.applyColorMap((np.nan_to_num(meters, nan=0).clip(0, 4)*255/4).astype('uint8'), cv2.COLORMAP_TURBO)
    preview[depth == 0] = 0
    if not cv2.imwrite(str(directory / 'depth_preview.jpg'), preview):
        raise OSError('Could not save depth preview')
    metadata.update(captured_at_utc=datetime.now(timezone.utc).isoformat(),
        finite_depth_fraction=float(np.mean(np.isfinite(meters))),
        depth_quantiles_m=np.nanquantile(meters, [.1, .5, .9]).tolist(),
        age_upper_bound_s_at_return=age_upper, pipeline_stopped=True,
        physical_mount_unassigned=True, metric_accuracy_verified=False,
        camera_to_robot_extrinsics_verified=False,
        color_artifact=str((directory / 'color.jpg').resolve()),
        depth_artifact=str((directory / 'depth_aligned_m.npy').resolve()),
        depth_preview_artifact=str((directory / 'depth_preview.jpg').resolve()),
        metadata_artifact=str((directory / 'metadata.json').resolve()))
    metadata['file_sha256'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in directory.iterdir() if p.name != 'metadata.json'}
    (directory / 'metadata.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2)+'\n')
    return metadata


def capture(serial, directory):
    known = json.loads((ROOT / 'config/calibration/index.json').read_text())['local_realsense_devices']
    if serial not in {v['serial'] for v in known}:
        raise ValueError('Use an enumerated official local-device serial')
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    remote = '/home/user/.local/share/gento02-rgbd-' + uuid.uuid4().hex
    ssh = ['ssh', '-S', str(ROOT / '.runtime/ssh-control'), '-o', 'BatchMode=yes',
           '-o', 'ConnectTimeout=5', '-o', 'StrictHostKeyChecking=yes',
           '-o', 'UserKnownHostsFile='+str(ROOT / 'config/ssh_known_hosts'), 'user@10.252.54.98']

    def run(command, *, timeout=20, **kwargs):
        return subprocess.run(ssh + [shlex.join(command)], check=True, timeout=timeout, **kwargs)

    run(['mkdir', '-p', remote])
    try:
        source = (ROOT / 'native/capture_realsense.cpp').read_bytes()
        run(['tee', remote+'/capture.cpp'], input=source, stdout=subprocess.DEVNULL)
        run(['timeout', '15', 'g++', '-O2', '-std=c++17', '-I/opt/ros/jazzy/include', remote+'/capture.cpp',
             '-L/opt/ros/jazzy/lib/aarch64-linux-gnu', '-Wl,-rpath,/opt/ros/jazzy/lib/aarch64-linux-gnu',
             '-lrealsense2', '-o', remote+'/capture'])
        began = time.monotonic()
        # One project reader per serial. Existing external owners remain untouched.
        run(['flock', '-n', '/home/user/.local/share/gento02-rgbd-'+serial+'.lock',
             'timeout', '--kill-after=2', '12', remote+'/capture', serial, remote],
            stdout=subprocess.DEVNULL)
        for name in ['metadata.json', 'color.rgb', 'depth_raw.z16', 'depth_aligned.z16']:
            data = run(['cat', remote+'/'+name], stdout=subprocess.PIPE, timeout=8).stdout
            (directory / name).write_bytes(data)
        metadata = json.loads((directory / 'metadata.json').read_text())
        metadata['cpp_source_sha256'] = hashlib.sha256(source).hexdigest()
        (directory / 'metadata.json').write_text(json.dumps(metadata)+'\n')
        return finalize_capture(directory, serial, elapsed_since_capture_start_s=time.monotonic()-began)
    finally:
        # This UUID directory is created only by this call; no official files are removed.
        try:
            run(['rm', '-rf', '--', remote], timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    metadata = capture(args.serial, args.output)
    print(json.dumps(metadata, ensure_ascii=False))


if __name__ == '__main__':
    main()
