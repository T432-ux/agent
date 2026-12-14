"""Session-local optical surface measurements and optional read-only base-frame previews."""
import base64
import colorsys
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import time
import uuid

import numpy as np

from .agent_contracts import AgentError, fields, identifier
from .g1_perception import CameraGeometry, deproject_depth_pixels
from .g1_perception_worker import decode_frame
from .g1_surface import (MIN_SEPARATION_MM, ViewPose, capture_view_pose, metric_endpoints,
                         optical_plane_offsets, principal_axes, principal_spans)


@dataclass
class Snapshot:
    camera: str
    captured: float
    sources: tuple
    profile: str
    geometry: CameraGeometry
    rgb: np.ndarray
    depth: np.ndarray
    candidates: dict = field(default_factory=dict)
    pose: ViewPose = field(default_factory=lambda: ViewPose('unverified_camera_to_robot'))


def _integers(values, length):
    return isinstance(values, list) and len(values) == length and all(type(value) is int for value in values)


def _bounds(box, camera):
    if not _integers(box, 4):
        raise AgentError('invalid_roi', 'Expected four integer native pixel bounds')
    left, top, right, bottom = box
    if not (0 <= left < right <= camera.width and 0 <= top < bottom <= camera.height):
        raise AgentError('invalid_roi', 'Box outside native image or empty')
    return left, top, right, bottom


def measure_surface(depth, camera, region):
    import cv2
    fields(region, {'label', 'box_px'})
    label = identifier(region['label'], 'label')
    left, top, right, bottom = _bounds(region['box_px'], camera)
    patch = depth[top:bottom, left:right]
    height, width = patch.shape
    column, row = width//2, height//2
    seed = int(patch[row, column])
    if seed in (0, 65535):
        raise AgentError('invalid_depth', 'No usable center depth; recenter the box')
    tolerance = .015 / camera.depth_scale_m
    mask = ((patch > 0) & (patch < 65535) & (np.abs(patch.astype(float)-seed) <= tolerance)).astype('uint8')
    count = cv2.floodFill(mask, None, (column, row), 2)[0]
    if count < 20 or count < patch.size*.15:
        raise AgentError('insufficient_support', 'Recenter or tighten the box around one surface')
    return {'label': label, **_surface_stats(patch, camera, mask == 2, left, top, patch.size)}


def _surface_stats(patch, camera, mask, left, top, area):
    rows, columns = np.where(mask)
    count = len(rows)
    if count > 8192:
        # A fixed stride can select only even columns on every row of a rectangular mask.
        # Cover both ends and keep the sampling symmetric about the median.
        indices = np.rint(np.linspace(0, count-1, 8192)).astype(np.intp)
        rows, columns = rows[indices], columns[indices]
    points = deproject_depth_pixels(np.c_[columns+left, rows+top],
                                    patch[rows, columns]*camera.depth_scale_m, camera)
    if not np.isfinite(points).all():
        raise AgentError('invalid_depth', 'Non-finite point cloud')
    low, high = np.percentile(points, [5, 95], axis=0)
    center, axes = principal_axes(points)
    spans = principal_spans(points, center, axes)
    axis = None
    if spans[0] > 0 and spans[0] >= 1.5*max(spans[1:]):
        dominant = axes[0]
        if dominant[np.argmax(np.abs(dominant))] < 0:
            dominant = -dominant
        axis = dominant.round(6).tolist()
    return {'surface_median_m': center.round(6).tolist(),
            'principal_span_p90_m': spans.round(6).tolist(), 'long_axis_unit': axis,
            'visible_span_p90_m': (high-low).round(6).tolist(), 'support_pixels': count,
            'coverage': round(count/area, 4)}


def _color_hint(samples, median):
    """Coarse appearance only. Withhold a name for mixed patches and boundary hues."""
    error = np.max(np.abs(samples.astype(np.int16) - median), axis=1)
    if np.mean(error <= 22) < .8:
        return None
    hue, saturation, value = colorsys.rgb_to_hsv(*(n / 255 for n in median))
    if value <= .13:
        return "black"
    if saturation < .1:
        return "white" if value >= .88 else "gray"
    if saturation < .26:
        return None
    degrees = hue * 360
    if 13 <= degrees <= 40 and value < .64:
        return "brown"
    if degrees < 9 or degrees > 348:
        return "red"
    for low, high, name in ((14, 37, "orange"), (43, 68, "yellow"), (78, 155, "green"),
                            (166, 191, "cyan"), (199, 251, "blue"), (258, 299, "purple"),
                            (312, 345, "pink")):
        if low <= degrees <= high:
            return name
    return None


def _candidate(frame, component, box, area, invalid_seed=False):
    left, top, right, bottom = box
    patch = frame.depth[top:bottom, left:right]
    samples = frame.rgb[top:bottom, left:right][component][::max(1, (area+8191)//8192)]
    color = np.median(samples, axis=0).astype(int).tolist()
    result = {'box_px': box, 'rgb': color, 'color_hint': _color_hint(samples, color),
              'area_px': area, 'metric_valid': False}
    if invalid_seed:
        return dict(result, reason='invalid_seed_depth')
    borders = (left == 0, top == 0, right == frame.geometry.width, bottom == frame.geometry.height)
    if sum(borders) >= 3 and area > .5*frame.depth.size:
        return dict(result, reason='unbounded_surface')
    valid = component & (patch > 0) & (patch < 65535)
    if valid.sum() < max(20, .5*area):
        return dict(result, reason='insufficient_depth')
    median = np.median(patch[valid])
    supported = valid & (np.abs(patch.astype(float)-median)*frame.geometry.depth_scale_m <= .015)
    if supported.sum() < max(20, .6*valid.sum(), .5*area):
        return dict(result, reason='mixed_depth')
    stats = _surface_stats(patch, frame.geometry, supported, left, top, area)
    return dict(result, metric_valid=True, stream_depth_m=round(float(median*frame.geometry.depth_scale_m), 6),
                **stats)


def _components(frame, box, color, tolerance, point, depth_hint=None):
    import cv2
    left, top, right, bottom = box
    lower = tuple(max(0, channel-tolerance) for channel in color)
    upper = tuple(min(255, channel+tolerance) for channel in color)
    mask = cv2.inRange(frame.rgb[top:bottom, left:right], lower, upper)
    invalid_seed = False
    if point is not None:
        seed = int(frame.depth[point[1], point[0]])
        invalid_seed = seed in (0, 65535)
        if not invalid_seed:
            radius = int(.015 / frame.geometry.depth_scale_m)
            depth_mask = cv2.inRange(frame.depth[top:bottom, left:right], max(1, seed-radius), min(65534, seed+radius))
            mask &= depth_mask
    if depth_hint is not None:
        center_m, radius_m = depth_hint
        low = max(1, int((center_m-radius_m)/frame.geometry.depth_scale_m))
        high = min(65534, int((center_m+radius_m)/frame.geometry.depth_scale_m))
        mask &= cv2.inRange(frame.depth[top:bottom, left:right], low, high)
    return _mask_components(frame, mask, left, top, point, invalid_seed)


def _mask_components(frame, mask, left=0, top=0, point=None, invalid_seed=False):
    import cv2
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=4)
    if point is not None:
        indexes = [int(labels[point[1]-top, point[0]-left])]
    else:
        indexes = np.flatnonzero(stats[1:, cv2.CC_STAT_AREA] >= 20)+1
        indexes = indexes[np.argsort(-stats[indexes, cv2.CC_STAT_AREA], kind='stable')]
    results = []
    for index in indexes[:4]:
        column, row, width, height, area = stats[index].tolist()
        if not index or area < 20:
            continue
        component = labels[row:row+height, column:column+width] == index
        bounds = [left+column, top+row, left+column+width, top+row+height]
        results.append(_candidate(frame, component, bounds, area, invalid_seed))
    return results, len(indexes) if results else 0


def _match(label, candidates, total):
    if not total:
        status = 'not_found'
    elif total > 1:
        status = 'ambiguous'
    elif candidates[0].get('reason') == 'unbounded_surface':
        status = 'unbounded'
    else:
        status = 'unique' if candidates[0]['metric_valid'] else 'no_metric_depth'
    return {'label': label, 'status': status, 'count': total, 'candidates': candidates}


def _check_reference(match, reference):
    if match['status'] != 'unique':
        return
    candidate = match['candidates'][0]
    if not reference['span_m']:
        match.update(status='review', reason='no_previous_metric_shape')
        return
    ratio = float(np.linalg.norm(candidate['visible_span_p90_m'])) / reference['span_m']
    match['span_ratio'] = round(ratio, 3)
    if not .5 <= ratio <= 2:
        match.update(status='inconsistent', reason='visible_span_changed')
        return
    previous = np.array(reference['box_px']).reshape(2, 2)
    current = np.array(candidate['box_px']).reshape(2, 2)
    shift = np.linalg.norm(current.mean(0)-previous.mean(0))
    diagonal = np.linalg.norm(previous[1]-previous[0])
    match['shift_in_box_diagonals'] = round(float(shift/diagonal), 3)
    if shift > diagonal:
        match.update(status='review', reason='moved_or_replaced')
    elif match.get('depth_assisted'):
        match.update(status='review', reason='weak_color_contrast')


def surface_extremes(regions):
    """Compare non-overlapping, valid same-frame surfaces. A close tie has no winner."""
    if len(regions) < 2 or any(not region.get("ok", True) for region in regions):
        return {"available": False, "reason": "need_all_surfaces"}
    if len({region["label"] for region in regions}) != len(regions):
        return {"available": False, "reason": "duplicate_label"}
    for i, row in enumerate(regions):
        first = row["box_px"]
        for other in regions[:i]:
            second = other["box_px"]
            if all(max(first[k], second[k]) < min(first[k+2], second[k+2]) for k in (0, 1)):
                return {"available": False, "reason": "overlapping_boxes"}
    results = {"available": True, "min_gap_mm": MIN_SEPARATION_MM}
    for metric, axis, low, high in (
        ("surface_median_m", 2, "nearest_to_camera", "farthest_from_camera"),
        ("visible_span_p90_m", 0, "narrowest", "widest"),
        ("surface_median_m", 0, "leftmost", "rightmost"),
    ):
        results[low], results[high] = metric_endpoints(regions, metric, axis)
    return results


def _check_compare(compare):
    if type(compare) is not bool:
        raise AgentError('invalid_request', 'compare must be a boolean')


def _support_plane(frame, rows, box):
    """Exclude all role boxes before sampling the surrounding surface in this frame."""
    left, top, right, bottom = box
    outside = np.ones((bottom-top, right-left), dtype=bool)
    for row in rows:
        x0, y0, x1, y1 = row['box_px']
        if not (left <= x0 < x1 <= right and top <= y0 < y1 <= bottom):
            return {'available': False, 'reason': 'surface_outside_box'}
        outside[y0-top:y1-top, x0-left:x1-left] = False
    patch = frame.depth[top:bottom, left:right]
    valid = outside & (patch > 0) & (patch < 65535)
    v, u = np.nonzero(valid)
    area = int(outside.sum())
    if len(u) < 80 or len(u) < area * .5:
        return {'available': False, 'reason': 'insufficient_plane_depth'}
    indices = np.linspace(0, len(u)-1, min(len(u), 8192), dtype=int)
    u, v = u[indices], v[indices]
    try:
        cloud = deproject_depth_pixels(np.c_[u+left, v+top], patch[v, u]*frame.geometry.depth_scale_m,
                                       frame.geometry)
    except AgentError as exc:
        return {'available': False, 'reason': exc.code}
    if not np.isfinite(cloud).all():
        return {'available': False, 'reason': 'invalid_depth'}
    result = optical_plane_offsets(cloud, rows)
    if result['available']:
        result['valid_fraction'] = round(float(valid.sum())/area, 4)
    return result


def _spatial_evidence(frame, rows, compare, support_box):
    ranking = surface_extremes(rows)
    single = len(rows) == 1 and rows[0].get('ok', True)
    usable = single or ranking['available']
    result = {}
    if compare:
        result['comparison'] = ranking
        result['base_link_preview'] = (frame.pose.preview(rows) if usable else
                                       {'available': False, 'reason': ranking['reason'], 'for_motion': False})
    if support_box is not None:
        plane = (_support_plane(frame, rows, support_box) if usable else
                 {'available': False, 'reason': ranking['reason']})
        result['support_plane'] = dict(plane, for_motion=False)
    return result


def _pair_relation(matches):
    if any(match['status'] != 'unique' for match in matches):
        return {'available': False, 'reason': 'need_two_unique_surfaces'}
    source, target = (match['candidates'][0] for match in matches)
    first, second = source['box_px'], target['box_px']
    if all(max(first[axis], second[axis]) < min(first[axis+2], second[axis+2]) for axis in (0, 1)):
        return {'available': False, 'reason': 'overlapping_boxes'}
    delta = np.subtract(target['surface_median_m'], source['surface_median_m'])
    return {'available': True, 'from': matches[0]['label'], 'to': matches[1]['label'],
            'delta_xyz_m': delta.round(6).tolist(), 'distance_m': round(float(np.linalg.norm(delta)), 6)}


class MeasurementSession:
    def __init__(self, backend, directory, *, clock=None):
        self.backend = backend
        self.clock = clock or backend.cache.clock
        self.directory = directory
        self.frames = {}

    def _capture(self, camera):
        rgb, depth, facts, _ = self.backend._rgbd_pair(camera)
        if (not facts or facts.get('depth_scale_verified') is not True
                or facts.get('rgb_depth_registered') is not True):
            raise AgentError('unverified_stream', 'Verified scale and RGB-D registration required')
        raw = Path(facts['profile']).read_bytes()
        if hashlib.sha256(raw).hexdigest() != facts['profile_sha256']:
            raise AgentError('calibration_mismatch', 'Stream profile changed since startup')
        profile = json.loads(raw)
        binding = profile.get('device_binding', {})
        if (profile.get('stream_contract_verified') is not True or binding.get('camera') != camera
                or not binding.get('sensor_serial') or binding['sensor_serial'] != facts.get('sensor_serial')):
            raise AgentError('calibration_mismatch', 'Stream profile belongs to a different camera')
        geometry = CameraGeometry(**profile['camera_geometry'])
        geometry.validate()
        if (not geometry.rgb_depth_registered or geometry.depth_scale_m != facts['depth_scale_m']
                or (geometry.width, geometry.height) != (facts['width'], facts['height'])):
            raise AgentError('calibration_mismatch', 'Native grid or depth scale no longer matches the profile')
        pixels = decode_frame(depth, depth_dtype='<u2').copy()
        colors = decode_frame(rgb).copy()
        receipts = (rgb['received_monotonic_s'], depth['received_monotonic_s'])
        sources = (rgb['source_timestamp_raw'], depth['source_timestamp_raw'])
        pose = capture_view_pose(profile, self.backend, receipts)
        return Snapshot(camera, min(receipts), sources, facts['profile_sha256'], geometry, colors, pixels, pose=pose)

    def _publish(self, frame):
        from PIL import Image
        frame_id = 'view_'+uuid.uuid4().hex
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory/(frame_id+'.png')
        Image.fromarray(frame.rgb).save(path, compress_level=1)
        self.frames[frame_id] = frame
        if len(self.frames) > 6:
            del self.frames[next(iter(self.frames))]
        return {'frame_id': frame_id, 'camera': frame.camera, 'view_artifact': str(path.resolve()),
                'size_px': [frame.geometry.width, frame.geometry.height], 'profile_sha256': frame.profile,
                'captured_monotonic_s': frame.captured}

    def view(self, camera, queries=None, compare=False, support_box_px=None):
        _check_compare(compare)
        if (compare or support_box_px is not None) and queries is None:
            raise AgentError('invalid_query', 'Spatial measurements require role queries on this view')
        started = time.perf_counter()
        frame = self._capture(camera)
        support_box = _bounds(support_box_px, frame.geometry) if support_box_px is not None else None
        matches = self._search(frame, queries) if queries is not None else None
        result = self._publish(frame)
        if matches is not None:
            return {**result, **self._matches_reply(result['frame_id'], started, matches, 'appearance',
                                                    compare, support_box)}
        return {**result, **self._reply(result['frame_id'], started)}

    def _frame(self, frame_id):
        identifier(frame_id, 'frame_id')
        if frame_id not in self.frames:
            raise AgentError('unknown_frame', 'Request a new view in this session')
        return self.frames[frame_id]

    def _reply(self, frame_id, started, **data):
        frame = self._frame(frame_id)
        age = self.clock()-frame.captured
        stale = not 0 <= age <= .35
        if stale:
            for name in ('comparison', 'relation'):
                if name in data:
                    data[name] = {'available': False, 'reason': 'stale_frame'}
            for name in ('base_link_preview', 'support_plane'):
                if name in data:
                    data[name] = {'available': False, 'reason': 'stale_frame', 'for_motion': False}
        return {'frame_id': frame_id, 'camera': frame.camera, 'coordinate_frame': 'color_optical',
                'depth_value_frame': frame.geometry.depth_value_frame,
                'camera_to_robot_verified': False, 'for_motion': False, 'receipt_age_s': round(age, 4),
                'stale': stale, **data,
                'tool_ms': round((time.perf_counter()-started)*1000, 2)}

    @staticmethod
    def _require_advance(previous, frame):
        if previous.camera != frame.camera or previous.profile != frame.profile:
            raise AgentError('camera_mismatch', 'Use the same camera and profile for refinement')
        if frame.captured <= previous.captured or any(new <= old for new, old in zip(frame.sources, previous.sources)):
            raise AgentError('nonadvancing_frame', 'Both RGB and depth must advance for refinement')

    def _reference(self, frame, reference_id):
        identifier(reference_id, 'reference_id')
        for previous in self.frames.values():
            if reference_id not in previous.candidates:
                continue
            self._require_advance(previous, frame)
            return previous.candidates[reference_id]
        raise AgentError('unknown_candidate', 'Select a candidate from a retained view')

    def _find(self, frame, query):
        fields(query, {'label'}, {'rgb', 'point_px', 'reference_id', 'box_px', 'tolerance'})
        label = identifier(query['label'], 'label')
        if len(query.keys() & {'rgb', 'point_px', 'reference_id'}) != 1:
            raise AgentError('invalid_query', 'Specify exactly one of rgb, point_px or reference_id')
        reference = self._reference(frame, query['reference_id']) if 'reference_id' in query else None
        tolerance = query.get('tolerance', reference['tolerance'] if reference else 35)
        if type(tolerance) is not int or not 0 <= tolerance <= 80:
            raise AgentError('invalid_query', 'Tolerance must be an integer in [0,80]')
        geometry = frame.geometry
        box = _bounds(query.get('box_px', [0, 0, geometry.width, geometry.height]), geometry)
        point = query.get('point_px')
        if 'point_px' in query:
            if not _integers(point, 2) or not (box[0] <= point[0] < box[2] and box[1] <= point[1] < box[3]):
                raise AgentError('invalid_query', 'Select a native pixel within the search box')
            color = frame.rgb[point[1], point[0]].tolist()
        elif reference:
            color = reference['rgb']
        else:
            color = query['rgb']
            if not _integers(color, 3) or not all(0 <= channel <= 255 for channel in color):
                raise AgentError('invalid_query', 'Expected three integer RGB channels in [0,255]')
        match = _match(label, *_components(frame, box, color, tolerance, point))
        if reference:
            if match['status'] == 'unbounded' and reference['span_m']:
                hint = reference['stream_depth_m'], max(.015, reference['span_m']/2)
                match = _match(label, *_components(frame, box, color, tolerance, point, depth_hint=hint))
                match['depth_assisted'] = True
            _check_reference(match, reference)
        match['tolerance'] = tolerance
        return match

    def measure_masks(self, frame_id, masks, compare=False):
        """Measure packed binary masks against the original native depth grid only."""
        _check_compare(compare)
        started = time.perf_counter()
        frame = self._frame(frame_id)
        if not isinstance(masks, list) or not 1 <= len(masks) <= 4:
            raise AgentError('invalid_mask', 'Supply 1 to 4 masks')
        matches = []
        count = frame.depth.size
        size = (count+7)//8
        for row in masks:
            fields(row, {'label', 'size_px', 'bits_base64'})
            label = identifier(row['label'], 'label')
            if not _integers(row['size_px'], 2) or row['size_px'] != [frame.geometry.width, frame.geometry.height]:
                raise AgentError('image_mismatch', 'Mask must use native RGB dimensions without resizing')
            encoded = row['bits_base64']
            if not isinstance(encoded, str) or len(encoded) != 4*((size+2)//3):
                raise AgentError('invalid_mask', 'Incorrect length for bit-packed mask')
            try:
                packed = base64.b64decode(encoded, validate=True)
            except ValueError as exc:
                raise AgentError('invalid_mask', 'Invalid mask encoding') from exc
            if len(packed) != size or (count % 8 and packed[-1] >> (count % 8)):
                raise AgentError('invalid_mask', 'Incorrect mask size or nonzero padding')
            pixels = np.unpackbits(np.frombuffer(packed, dtype=np.uint8), bitorder='little', count=count)
            matches.append(_match(label, *_mask_components(frame, pixels.reshape(frame.depth.shape))))
        self._check_labels(matches)
        return self._matches_reply(frame_id, started, matches, 'supplied_masks', compare)

    def refine_object(self, frame_id, candidate_ids, compare=False):
        """Reacquire appearances in a single newer frame without a model round trip."""
        _check_compare(compare)
        started = time.perf_counter()
        previous = self._frame(frame_id)
        if not isinstance(candidate_ids, list) or not 1 <= len(candidate_ids) <= 4:
            raise AgentError('invalid_query', 'Provide 1 to 4 candidate IDs')
        queries = []
        for key in candidate_ids:
            if identifier(key, 'candidate_id') not in previous.candidates:
                raise AgentError('unknown_candidate', 'Select candidates from the stated frame')
            queries.append({'label': previous.candidates[key]['label'], 'reference_id': key})
        self._check_labels(queries)
        frame = self._capture(previous.camera)
        matches = self._search(frame, queries)
        view = self._publish(frame)
        return {**view, 'previous_frame_id': frame_id,
                **self._matches_reply(view['frame_id'], started, matches, 'appearance', compare)}

    @staticmethod
    def _check_labels(rows):
        if len({row['label'] for row in rows}) != len(rows):
            raise AgentError('invalid_query', 'Role labels must be distinct')

    def find_object(self, frame_id, queries, compare=False):
        _check_compare(compare)
        started = time.perf_counter()
        matches = self._search(self._frame(frame_id), queries)
        return self._matches_reply(frame_id, started, matches, 'appearance', compare)

    def _search(self, frame, queries):
        if not isinstance(queries, list) or not 1 <= len(queries) <= 4:
            raise AgentError('invalid_query', 'Provide 1 to 4 role queries')
        matches = [self._find(frame, query) for query in queries]
        self._check_labels(matches)
        for match in matches:
            if match['status'] in ('review', 'inconsistent', 'unbounded'):
                continue
            for candidate in match['candidates']:
                key = 'cand_'+uuid.uuid4().hex
                candidate['candidate_id'] = key
                frame.candidates[key] = {
                    'label': match['label'], 'rgb': candidate['rgb'].copy(), 'tolerance': match['tolerance'],
                    'box_px': candidate['box_px'].copy(),
                    'span_m': float(np.linalg.norm(candidate['visible_span_p90_m'])) if candidate['metric_valid'] else None,
                    'stream_depth_m': candidate.get('stream_depth_m'),
                }
                if len(frame.candidates) > 64:
                    del frame.candidates[next(iter(frame.candidates))]
        return matches

    def _matches_reply(self, frame_id, started, matches, basis, compare, support_box=None):
        extra = {'relation': _pair_relation(matches)} if len(matches) == 2 else {}
        if compare or support_box is not None:
            rows = [dict(match['candidates'][0], label=match['label'])
                    if match['status'] == 'unique' else {'ok': False} for match in matches]
            extra.update(_spatial_evidence(self._frame(frame_id), rows, compare, support_box))
        return self._reply(frame_id, started, matches=matches, basis=basis, identity_verified=False, **extra)

    def measure(self, frame_id, regions, compare=False, support_box_px=None):
        _check_compare(compare)
        started = time.perf_counter()
        frame = self._frame(frame_id)
        support_box = _bounds(support_box_px, frame.geometry) if support_box_px is not None else None
        if not isinstance(regions, list) or not 1 <= len(regions) <= 8:
            raise AgentError('invalid_request', 'Provide 1 to 8 regions')
        results = []
        for index, region in enumerate(regions):
            try:
                results.append({'index': index, 'ok': True, **measure_surface(frame.depth, frame.geometry, region)})
            except AgentError as exc:
                results.append({'index': index, 'ok': False, 'error': exc.payload()})
        extra = {}
        if compare or support_box is not None:
            rows = [dict(row, box_px=region['box_px']) if row["ok"] else row
                    for row, region in zip(results, regions)]
            extra.update(_spatial_evidence(frame, rows, compare, support_box))
        return self._reply(frame_id, started, regions=results, **extra)
