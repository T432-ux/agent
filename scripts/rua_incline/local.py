"""Local-only model endpoint. Never change another component's port or alias."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

spec = spec_from_file_location(
    "incline_reader", Path(__file__).resolve().parents[1] / "rua_focus/reader.py"
)
reader = module_from_spec(spec)
spec.loader.exec_module(reader)
reader.PORT = 18794
reader.ALIAS = "rua-incline-cpu"

if __name__ == "__main__":
    reader.main()
