"""Local-only model endpoint. Never change another component's port or alias."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

spec = spec_from_file_location(
    "compass_reader", Path(__file__).resolve().parents[1] / "rua_focus/reader.py"
)
reader = module_from_spec(spec)
spec.loader.exec_module(reader)
reader.PORT = 18787
reader.ALIAS = "rua-direction-cpu"

if __name__ == "__main__":
    reader.main()
