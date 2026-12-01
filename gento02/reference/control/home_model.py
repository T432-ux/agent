"""Validated Home presets and launch-time MJCF copy. No ROS commands."""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import uuid
import xml.etree.ElementTree as ET

MODEL_RELATIVE = 'mjcf/Gento_Luna_v3_680/Gento_Luna_v3_680.xml'
SCENE_NAME = 'scene_teleop_luna_v3_680.xml'
MODEL_SHA256 = '6f0b07f7e505bcb454b05427e339b01cf311545b2c0399cc17334b540d6d6de0'
VENDOR_MODEL_SHA256 = '7602f2cad18832840d93c7a599f4e8d17f1a12e2a0dd3405b2219cba265c3008'
# These exact models differ only in the home keyframe; geometry and limits match.
COMPATIBLE_MODEL_SHA256S = frozenset((MODEL_SHA256, VENDOR_MODEL_SHA256))
PROJECT_HOME_QPOS = (0, .781584117654, -1.32102566275, .539441545095, 0, 0, 0, 0,
                     1.57, -1.41, -1.3, -1.57, -.151, -.01, .157,
                     -1.57, -1.41, 1.3, -1.57, .151, -.01, -.157)
DEFAULT_FILE = Path('/var/log/apex/diagnostics/tianji-home-presets/default.json')
CURRENT_MODE_TARGETS = [2, 1, 1, 0]


def compatible_model_sha256(value):
    return isinstance(value, str) and value in COMPATIBLE_MODEL_SHA256S


def validate_mode_targets(targets):
    if (not isinstance(targets, list) or len(targets) != 4
            or any(type(v) is not int for v in targets)
            or targets[0] not in (1, 2) or targets[1] != 1
            or targets[2] not in (1, 2) or targets[3] != 0):
        raise RuntimeError('仅支持双臂联动及腰身的位置/阻抗模式；头部固定位置，升降保持原配置。')
    return list(targets)


def prepare_control_launch(default_file=DEFAULT_FILE):
    """Native mode mapping is read on driver startup; never changes live state."""
    path = Path(default_file)
    if not path.exists():
        return {}
    if path.is_symlink() or path.stat().st_size > 512000:
        raise RuntimeError('Invalid mode/Home library')
    value = json.loads(path.read_text(encoding='utf-8'))
    if value.get('version') != 1 or not compatible_model_sha256(value.get('model_sha256')):
        raise RuntimeError('Mode/Home library version mismatch')
    return {'mode3_targets': validate_mode_targets(value.get('mode_targets', CURRENT_MODE_TARGETS))}


def atomic_json(path, value):
    path = Path(path)
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex)
    try:
        with temporary.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
        temporary.chmod(0o644)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class HomeModel:
    def __init__(self, model):
        self.path = Path(model)
        self.raw = self.path.read_bytes()
        self.sha256 = hashlib.sha256(self.raw).hexdigest()
        if not compatible_model_sha256(self.sha256):
            raise RuntimeError('当前机器人模型尚未验证，暂不能设置 Home。')
        root = ET.fromstring(self.raw)
        joints = [j for b in root.find('worldbody').iter('body') for j in b.findall('joint')]
        self.names = [j.get('name') for j in joints]
        if len(set(self.names)) != 22 or root.find('compiler').get('angle') != 'radian':
            raise RuntimeError('Home 模型关节布局不匹配。')
        self.limits = {j.get('name'): tuple(map(float, j.get('range').split())) for j in joints}
        qpos = list(map(float, root.find("keyframe/key[@name='home']").get('qpos').split()))
        if len(qpos) != 22:
            raise RuntimeError('原 Home 关节数量不匹配。')
        self.original = dict(zip(self.names, qpos))
        self.validate(self.original)
        # Preserve the previously confirmed raised baseline across vendor upgrades.
        self.project_original = self.validate(dict(zip(self.names, PROJECT_HOME_QPOS)))

    def validate(self, positions):
        if not isinstance(positions, dict) or set(positions) != set(self.names):
            raise RuntimeError('Home 必须包含完整的身体、头部和双臂 22 个关节。')
        for name in self.names:
            value = positions[name]
            if type(value) not in (int, float) or not math.isfinite(value):
                raise RuntimeError('Home 关节角度无效：' + name)
            lo, hi = self.limits[name]
            if not lo <= value <= hi:
                raise RuntimeError('Home 关节角度超出模型限位：' + name)
        return {name: float(positions[name]) for name in self.names}

    def export(self, preset):
        return {'version': 1, 'model_sha256': self.sha256, 'preset_id': preset['id'],
                'name': preset['name'], 'positions': self.validate(preset['positions'])}

    def check_export(self, value):
        if (not isinstance(value, dict) or value.get('version') != 1
                or not compatible_model_sha256(value.get('model_sha256'))):
            raise RuntimeError('默认 Home 配置版本或模型不匹配。')
        return self.validate(value.get('positions'))


def prepare_launch(description_share, default_file=DEFAULT_FILE):
    """Called only on an explicitly started teleop launch. Never starts motion."""
    default_file = Path(default_file)
    if not default_file.exists():
        return {}
    if default_file.is_symlink() or default_file.stat().st_size > 512000:
        raise RuntimeError('Invalid default Home file')
    model = HomeModel(Path(description_share) / MODEL_RELATIVE)
    value = json.loads(default_file.read_text(encoding='utf-8'))
    if 'presets' in value:
        if not compatible_model_sha256(value.get('model_sha256')) or value.get('version') != 1:
            raise RuntimeError('Home library model mismatch')
        presets = [p for p in value['presets'] if p['id'] == value.get('default_id')]
        if len(presets) != 1:
            raise RuntimeError('Default Home is missing or duplicated')
        value = model.export(presets[0])
    positions = model.check_export(value)
    # Original Home uses the untouched vendor scene, including its exact bytes.
    if positions == model.original:
        return {}
    scene_path = model.path.with_name(SCENE_NAME)
    scene = ET.parse(scene_path).getroot()
    includes = scene.findall('include')
    if len(includes) != 1 or includes[0].get('file') != model.path.name:
        raise RuntimeError('Unsupported teleop scene includes')
    identity = hashlib.sha256(json.dumps(positions, sort_keys=True).encode()).hexdigest()
    output = default_file.parent / 'generated' / identity
    output.mkdir(parents=True, exist_ok=True)
    root = ET.fromstring(model.raw)
    compiler = root.find('compiler')
    compiler.set('meshdir', str((model.path.parent / compiler.get('meshdir')).resolve()))
    if root.findall('include') or root.findall('.//texture[@file]'):
        raise RuntimeError('Unsupported external model assets')
    root.find("keyframe/key[@name='home']").set('qpos', ' '.join(format(positions[n], '.17g') for n in model.names))
    model_copy = output / model.path.name
    # Keep name=home before qpos: the installed QP uses an ordered regex parser.
    ET.ElementTree(root).write(model_copy, encoding='utf-8', xml_declaration=True)
    includes[0].set('file', str(model_copy))
    scene_copy = output / SCENE_NAME
    ET.ElementTree(scene).write(scene_copy, encoding='utf-8', xml_declaration=True)
    return {'mink_scene_file': str(scene_copy)}
