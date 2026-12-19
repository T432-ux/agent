#!/usr/bin/env bash
# A local-only MuJoCo + replay desk. SkyRUA has its own Linux environment.
set -euo pipefail
cd -- "$(dirname -- "$0")"
export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
export MUJOCO_GL="${MUJOCO_GL:-egl}" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
if [[ "$MUJOCO_GL" == egl ]]; then
  export PYOPENGL_PLATFORM=egl
fi
sim="${RUA_PYTHON:-.venv-workbench/bin/python}"
if [[ -z "${RUA_PYTHON:-}" ]]; then
  if command -v uv >/dev/null 2>&1; then
    [[ -x "$sim" ]] || uv venv .venv-workbench --python 3.12
    "$sim" -B -c 'import cv2, mujoco, numpy, PIL, scipy' 2>/dev/null ||
      uv pip install --python "$sim" -r scripts/rua_board/requirements.txt
  else
    [[ -x "$sim" ]] || python3.12 -m venv .venv-workbench
    "$sim" -B -c 'import cv2, mujoco, numpy, PIL, scipy' 2>/dev/null ||
      "$sim" -m pip install -r scripts/rua_board/requirements.txt
  fi
fi
"$sim" -B scripts/rua_board/prepare.py ||
  echo 'Browser Python unavailable. Replay and manual mode can still work.' >&2
exec "$sim" -B scripts/rua_board/serve.py "$@"
