"""Run a distinct local text-only audit using the established CPU deployment."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
spec = spec_from_file_location(
    "cpu_scope", Path(__file__).resolve().parents[1] / "rua_focus/reader.py"
)
reader = module_from_spec(spec)
spec.loader.exec_module(reader)

reader.PORT = 18764
reader.ALIAS = "rua-scope-cpu"

if __name__ == "__main__":
    reader.main()
