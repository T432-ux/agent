#!/usr/bin/env bash
set -euo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"
if [[ ! -f vendor/manifest.json ]]; then
  echo '缺少 vendor/manifest.json；请先按 README 导入 G1 依赖。' >&2
  exit 1
fi
if [[ ! -x .tools/bootstrap/bin/uv ]]; then
  python3 -m venv .tools/bootstrap
  .tools/bootstrap/bin/python -m pip install --disable-pip-version-check --index-url https://pypi.org/simple 'uv==0.13.5'
fi
export UV_CACHE_DIR="$PROJECT_ROOT/.cache/uv"
export UV_PYTHON_INSTALL_DIR="$PROJECT_ROOT/.runtime/python"
export UV_PYTHON_PREFERENCE=only-managed
.tools/bootstrap/bin/uv python install 3.10.22 --no-bin
if [[ ! -x .venv/bin/python ]]; then
  .tools/bootstrap/bin/uv venv --python 3.10.22 .venv
fi
dependency_args=(-r requirements.txt)
if [[ -f requirements.lock.txt ]]; then
  dependency_args+=(-c requirements.lock.txt)
fi
.tools/bootstrap/bin/uv pip install --python .venv/bin/python --index-url https://pypi.org/simple --only-binary :all: "${dependency_args[@]}"
.venv/bin/python - <<'PY'
from pathlib import Path
import sysconfig
root = Path.cwd()
pth = Path(sysconfig.get_paths()['purelib']) / 'gpt_g1_workspace.pth'
pth.write_text(str(root / 'vendor/python') + '\n' + str(root / 'src') + '\n')
PY
.tools/bootstrap/bin/uv pip freeze --python .venv/bin/python > requirements.lock.txt
echo '环境已准备。运行 bash scripts/g1.sh doctor 检查。'
