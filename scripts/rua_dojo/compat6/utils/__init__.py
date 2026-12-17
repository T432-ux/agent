"""Keep the benchmark's two utils/ namespaces ahead of Kit extensions."""

import os
from pathlib import Path

_root = Path(os.environ["RUA_EVAL_ROOT"])
__path__ = [str(_root / "utils"), str(_root / "XPolicyLab" / "utils")]
