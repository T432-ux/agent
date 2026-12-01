"""Read Tool's applied identity and versioned input capabilities as data."""
import os
from pathlib import Path
import re
import shlex


def read_tool_context(path=None):
    source = Path(path or os.environ.get('APEX_TOOL_RUNTIME_FILE', '/etc/apex/tool/generated/current/runtime.env'))
    if not source.exists():
        return {'APEX_TOOL_TYPE': 'none', 'APEX_TOOL_CONTEXT_VERSION': '1',
                'APEX_TOOL_REQUIRES_GLOVE': '0'}
    result = {}
    for raw in source.read_text().splitlines():
        fields = shlex.split(raw, comments=True)
        if not fields:
            continue
        if len(fields) != 1 or '=' not in fields[0]:
            raise ValueError('Invalid applied Tool context')
        key, value = fields[0].split('=', 1)
        if key == 'APEX_TOOL_TYPE':
            if not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', value):
                raise ValueError('Invalid applied Tool identity')
            result[key] = value
        elif key in {'APEX_TOOL_CONFIG_REVISION', 'APEX_TOOL_CONTEXT_VERSION'}:
            parsed = int(value)
            if parsed < 1:
                raise ValueError('Invalid Tool context version/revision')
            result[key] = str(parsed)
        elif key == 'APEX_TOOL_REQUIRES_GLOVE':
            if value not in {'0', '1'}:
                raise ValueError('Invalid Tool input capability')
            result[key] = value
    if 'APEX_TOOL_TYPE' not in result:
        raise ValueError('Applied Tool context has no identity')
    return result


def tool_glove_mode(path=None):
    context = read_tool_context(path)
    if context.get('APEX_TOOL_CONTEXT_VERSION') != '1' or 'APEX_TOOL_REQUIRES_GLOVE' not in context:
        raise ValueError('Unsupported Tool input capability contract; upgrade the Tool package before starting Teleop')
    return (os.environ.get('APEX_GLOVE_MODE', '').strip().lower() == 'true'
            or os.environ.get('APEX_TELEOP_MODE', 'controller').strip().lower() == 'dexhand'
            or context['APEX_TOOL_REQUIRES_GLOVE'] == '1')
