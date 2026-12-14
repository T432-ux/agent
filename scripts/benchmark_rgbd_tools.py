"""Offline comparison of G1 RGB-D tool responses; no SDK, model or robot."""
import argparse
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace

import numpy as np

from gpt_g1.agent_memory import write_json
from gpt_g1.agent_tool import AgentTools
from gpt_g1.g1_backend import G1Backend
from gpt_g1.g1_rgbd import configured_stream_geometry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    options = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    config = json.loads((root/'config/robot.json').read_text(encoding='utf8'))
    facts = configured_stream_geometry(config)
    width, height = facts['head']['width'], facts['head']['height']
    raw = np.full((height, width), 1000, dtype='<u2')
    raw[:, width//2:] = 600
    colors = np.zeros((height, width, 3), dtype=np.uint8)
    colors[300:500, 200:400] = [180, 65, 25]
    colors[300:500, 800:1000] = [20, 150, 210]
    common = dict(width=width, height=height, encoding='UNCOMPRESSED', frame_count=1,
                  received_monotonic_s=10., packet_identity=(1, 10, 10), source_timestamp_raw=10)
    history = {'head': [dict(common, color_format='RGB', payload=colors.tobytes())],
               'head_depth': [dict(common, color_format='RS2_FORMAT_Z16', payload=raw.tobytes())]}
    transport = SimpleNamespace(rgbd_stream_geometry=facts, camera_frame_history=lambda: history)
    backend = G1Backend(SimpleNamespace(clock=lambda: 10.1), transport, SimpleNamespace(model_id='fixture'))
    regions = [{'label': 'left', 'box_px': [200,300,400,500]},
               {'label': 'right', 'box_px': [800,300,1000,500]}]
    queries = [{'label': 'left', 'rgb': [180, 65, 25]}, {'label': 'right', 'rgb': [20, 150, 210]}]
    samples = {name: [] for name in ('get_rgbd_frame', 'get_rgbd_view', 'measure_rgbd',
                                     'view_then_find', 'view_with_queries')}
    with tempfile.TemporaryDirectory() as directory:
        tools = AgentTools(SimpleNamespace(_g1=True, _native=True, backend=backend, data_dir=Path(directory)))
        for repeat in range(21):
            order = ['get_rgbd_frame', 'get_rgbd_view', 'view_then_find', 'view_with_queries']
            if repeat % 2:
                order.reverse()
            relations = []
            frame_id = None
            for name in order+['measure_rgbd']:
                args = {'camera': 'head'} if name != 'measure_rgbd' else {'frame_id': frame_id, 'regions': regions}
                method = 'get_rgbd_view' if name.startswith('view_') else name
                if name == 'view_with_queries':
                    args['queries'] = queries
                start = time.perf_counter()
                reply = tools.dispatch(method, args)
                size = len(json.dumps(reply, ensure_ascii=False, allow_nan=False).encode())
                if name == 'view_then_find' and reply['ok']:
                    reply = tools.dispatch('find_object', {'frame_id': reply['result']['frame_id'], 'queries': queries})
                    size += len(json.dumps(reply, ensure_ascii=False, allow_nan=False).encode())
                elapsed = (time.perf_counter()-start)*1000
                if not reply['ok']:
                    raise RuntimeError(reply)
                if name == 'get_rgbd_view':
                    frame_id = reply['result']['frame_id']
                if name == 'measure_rgbd' and not all(row['ok'] for row in reply['result']['regions']):
                    raise RuntimeError(reply)
                if name.startswith('view_'):
                    relations.append(reply['result']['relation'])
                if repeat:
                    samples[name].append((elapsed, size))
            if not relations[0]['available'] or relations[0] != relations[1]:
                raise RuntimeError('Combined and separate calls must measure the same relative offset')
    report = {'scope': 'synthetic_dispatch_only', 'size_px': [width, height],
              'warmups': 1, 'hardware_commands': 0, 'model_requests': 0, 'tools': {}}
    for name, values in samples.items():
        durations, sizes = np.array(values).T
        report['tools'][name] = dict(n=len(values), median_bytes=int(np.median(sizes)),
                                     p50_ms=round(float(np.median(durations)), 2),
                                     p95_ms=round(float(np.percentile(durations, 95, method='inverted_cdf')), 2))
        print(name, report['tools'][name])
    if options.output:
        write_json(options.output, report)


if __name__ == '__main__':
    main()
