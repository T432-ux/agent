"""Bounded RGB-D timing, separate from spatial and robot calibration."""
from dataclasses import dataclass
import math


def configured_stream_geometry(config):
    """Load hash-bound stream facts without authorizing camera-to-robot motion."""
    import hashlib
    import json
    from pathlib import Path
    from .g1_perception import CameraGeometry
    result = {}
    for camera, reference in config.get('rgbd_stream_geometry', {}).items():
        if camera not in ('head', 'hand_left', 'hand_right'):
            raise ValueError('Unknown RGB-D camera')
        path = Path(reference['profile'])
        if path.parts[:2] == ('assets', 'g1'):
            path = Path(__file__).resolve().parents[2]/path
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != reference['sha256']:
            raise ValueError('RGB-D stream profile changed; revalidate its evidence')
        profile = json.loads(raw)
        binding = profile.get('device_binding', {})
        if (profile.get('stream_contract_verified') is not True or binding.get('camera') != camera
                or not str(binding.get('sensor_serial', '')).isdecimal()
                or config.get('camera_topics', {}).get(camera) != '/camera/'+camera+'_color'
                or config.get('camera_topics', {}).get(camera+'_depth', '/camera/'+camera+'_depth') != '/camera/'+camera+'_depth'):
            raise ValueError('RGB-D stream evidence does not match the configured camera')
        geometry = CameraGeometry(**profile['camera_geometry'])
        geometry.validate()
        pairing = config.get('rgbd_pairing', {}).get(camera)
        if pairing and (pairing.get('sensor_serial') != binding['sensor_serial']
                        or (pairing.get('width'), pairing.get('height')) != (geometry.width, geometry.height)):
            raise ValueError('Timing and geometry profiles refer to different wrist devices')
        if not geometry.rgb_depth_registered:
            raise ValueError('Stream contract must identify the registered color pixel grid')
        if any(not profile.get('verification', {}).get(key) for key in ('depth_scale', 'rgb_depth_registration')):
            raise ValueError('Missing stream scale or registration evidence')
        result[camera] = {'width': geometry.width, 'height': geometry.height,
            'depth_scale_m': geometry.depth_scale_m, 'depth_scale_verified': True,
            'rgb_depth_registered': True, 'depth_pixel_frame': 'color_optical',
            'depth_value_frame': geometry.depth_value_frame,
            'sensor_serial': binding['sensor_serial'], 'profile': str(path.resolve()),
            'profile_sha256': reference['sha256'], 'camera_to_robot_verified': False,
            'tool_contact_verified': False}
    return result


def frame_stream_geometry(contracts, camera, color, depth):
    row = contracts.get(camera)
    if row is None:
        return None
    if any((frame.get('width'), frame.get('height')) != (row['width'], row['height']) for frame in (color, depth)):
        raise ValueError('RGB-D frame dimensions differ from the bound stream profile')
    if depth.get('color_format') != 'RS2_FORMAT_Z16':
        raise ValueError('RGB-D stream profile requires raw Z16 depth')
    return dict(row)


@dataclass(frozen=True)
class SourcePairingPolicy:
    """An inspected publisher may timestamp color and depth separately in ns."""
    camera: str
    width: int
    height: int
    max_source_gap_ns: int
    sensor_serial: str
    publisher_sha256: str
    evidence: str
    source_clock_unit: str = 'ns'

    def __post_init__(self):
        if self.camera not in ('hand_left', 'hand_right') or self.source_clock_unit != 'ns':
            raise ValueError('Bounded source pairing is only configured for inspected wrist publishers')
        if any(type(v) is not int or v <= 0 for v in (self.width, self.height, self.max_source_gap_ns)):
            raise ValueError('Pairing dimensions and source gap must be positive integers')
        if self.max_source_gap_ns > 1_000_000:
            raise ValueError('Wrist source pairing cannot exceed one millisecond')
        if (not isinstance(self.sensor_serial, str) or not self.sensor_serial.isdecimal()
                or not isinstance(self.evidence, str) or not self.evidence.strip()
                or not isinstance(self.publisher_sha256, str) or len(self.publisher_sha256) != 64
                or any(c not in '0123456789abcdef' for c in self.publisher_sha256)):
            raise ValueError('Pairing must retain the device identity and inspected publisher evidence')


def configured_pairing_policies(config):
    policies = {}
    for camera, row in config.get('rgbd_pairing', {}).items():
        policy = SourcePairingPolicy(camera=camera, **row)
        topics = config.get('camera_topics', {})
        if topics.get(camera) != '/camera/'+camera+'_color':
            raise ValueError('Pairing policy does not match the selected RGB topic')
        if topics.get(camera+'_depth', '/camera/'+camera+'_depth') != '/camera/'+camera+'_depth':
            raise ValueError('Pairing policy does not match the selected depth topic')
        policies[camera] = policy
    return policies


def pairing_evidence(color, depth, policy=None):
    return {'mode': 'same_sequence_bounded_source_ns' if policy else 'exact_source_and_sequence',
            'source_gap_ns': depth['source_timestamp_raw']-color['source_timestamp_raw'] if policy else None,
            'max_source_gap_ns': policy.max_source_gap_ns if policy else 0,
            'sensor_serial': policy.sensor_serial if policy else None,
            'publisher_sha256': policy.publisher_sha256 if policy else None,
            'evidence': policy.evidence if policy else None,
            'exposure_clock_synchronized_to_robot': False}


def matched_rgbd(history, color, depth, now_s, *, max_age_s=.5, policy=None):
    """Exact identity by default; explicit wrist contracts permit <=1 ms skew.

    Sequence equality, fresh receipt and <=50 ms delivery gap still apply.
    Multiple distinct possible counterparts are ambiguous and rejected.
    """
    if not math.isfinite(now_s) or not 0 < max_age_s <= .5:
        return None
    if policy is not None and (not isinstance(policy, SourcePairingPolicy)
                              or color != policy.camera or depth != policy.camera+'_depth'):
        raise ValueError('Pairing policy belongs to a different camera')
    def identity(row):
        key = row.get("packet_identity", ())
        stamp = row.get("source_timestamp_raw")
        if len(key) != 3 or type(key[0]) is not int or type(stamp) is not int or stamp <= 0 or key[2] != stamp:
            return None
        receipt = row.get('received_monotonic_s')
        if not isinstance(receipt, (float, int)) or not 0 <= now_s-receipt <= max_age_s:
            return None
        if policy and (row.get('width'), row.get('height')) != (policy.width, policy.height):
            return None
        return key[0], stamp
    colors = {tuple(row['packet_identity']): row for row in history.get(color, ()) if identity(row) is not None}
    depths = {tuple(row['packet_identity']): row for row in history.get(depth, ()) if identity(row) is not None}
    limit = policy.max_source_gap_ns if policy else 0
    matches = [(ck, dk) for ck, a in colors.items() for dk, b in depths.items()
               if ck[0] == dk[0] and abs(a['source_timestamp_raw']-b['source_timestamp_raw']) <= limit
               and abs(a['received_monotonic_s']-b['received_monotonic_s']) <= .05
               and (policy is None or b.get('color_format') == 'RS2_FORMAT_Z16')]
    color_degree, depth_degree = {}, {}
    for ck, dk in matches:
        color_degree[ck] = color_degree.get(ck, 0)+1
        depth_degree[dk] = depth_degree.get(dk, 0)+1
    pairs = [(colors[ck], depths[dk]) for ck, dk in matches
             if color_degree[ck] == 1 and depth_degree[dk] == 1]
    if not pairs:
        return None
    return max(pairs, key=lambda pair: min(row["received_monotonic_s"] for row in pair))


def stream_status(history, now_s, *, pairing_policies=None, stream_geometry=None):
    """Availability and temporal pairing, explicitly separate from calibration."""
    result = {}
    for camera in ("head", "hand_left", "hand_right"):
        row = {}
        for kind, key in (("rgb", camera), ("depth", camera + "_depth")):
            frames = history.get(key, ())
            last = frames[-1] if frames else None
            age = now_s-last["received_monotonic_s"] if last else None
            row[kind] = {"received": last is not None, "fresh": age is not None and 0 <= age <= .35,
                         "age_s": age, "frames_received": last.get("frame_count") if last else 0}
        policy = (pairing_policies or {}).get(camera)
        pair = matched_rgbd(history, camera, camera + "_depth", now_s, max_age_s=.35, policy=policy)
        row.update(paired=pair is not None, depth_scale_verified=False, spatial_registration_verified=False)
        if pair:
            row['pairing'] = pairing_evidence(*pair, policy)
            try:
                geometry = frame_stream_geometry(stream_geometry or {}, camera, *pair)
                if geometry:
                    row.update(depth_scale_verified=True, spatial_registration_verified=True,
                               stream_geometry=geometry)
            except ValueError as exc:
                row['stream_geometry_error'] = str(exc)
        # D405 can publish matching frame numbers with different source stamps.
        # Expose this separately; a sequence match alone cannot authorize motion.
        colors = {r['packet_identity'][0]: r for r in history.get(camera, ())
                  if len(r.get('packet_identity', ())) == 3 and
                  0 <= now_s-r['received_monotonic_s'] <= .35}
        candidates = [(colors[r['packet_identity'][0]], r)
                      for r in history.get(camera+'_depth', ())
                      if len(r.get('packet_identity', ())) == 3 and r['packet_identity'][0] in colors
                      and 0 <= now_s-r['received_monotonic_s'] <= .35]
        if candidates:
            color, depth = max(candidates, key=lambda p: min(x['received_monotonic_s'] for x in p))
            a, b = color.get('source_timestamp_raw'), depth.get('source_timestamp_raw')
            row['sequence_match_diagnostic'] = {
                'sequence': color['packet_identity'][0],
                'depth_minus_rgb_source_ticks': b-a if type(a) is int and type(b) is int else None,
                'receipt_gap_s': depth['received_monotonic_s']-color['received_monotonic_s'],
                'source_clock_unit': 'ns' if policy else 'unverified_native', 'usable_as_verified_pair': pair is not None}
        result[camera] = row
    return result
