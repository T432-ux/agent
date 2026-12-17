"""Check the optional legacy keyword adapter without launching Kit."""

from contextlib import redirect_stdout
import importlib.util
from io import StringIO
from pathlib import Path
import unittest


HERE = Path(__file__).resolve().parents[1] / "scripts/rua_fluid/exts/rua.pbd/ruapbd"
spec = importlib.util.spec_from_file_location("pbd_guard", HERE / "guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class FluidTests(unittest.TestCase):
    def test_empty_fields_leave_every_other_value_intact(self):
        calls = []
        result = object()

        def native(stage, path, density=None, cohesion=None):
            calls.append((stage, path, density, cohesion))
            return result

        fn = guard.adapt(native)
        with redirect_stdout(StringIO()) as report:
            self.assertIs(
                fn("foo", "bar", drag=None, lift=None, density=735.0, cohesion=0.41),
                result,
            )
        self.assertEqual(calls, [("foo", "bar", 735.0, 0.41)])
        self.assertIn("drag lift", report.getvalue())
        self.assertIs(fn("native", "call"), result)
        self.assertEqual(calls[-1], ("native", "call", None, None))
        with self.assertRaises(TypeError):
            fn("a", "b", other=None)

    def test_cannot_substitute_any_numeric_value(self):
        def untouched(*args, **kwargs):
            raise AssertionError

        for k in ["drag", "lift"]:
            for v in [0, 0.0, False, 0.1, -0.08, "none"]:
                with self.subTest(field=k, value=v), self.assertRaises(ValueError):
                    guard.adapt(untouched)(**{k: v})

    def test_legacy_api_must_not_use_this_adapter(self):
        with self.assertRaises(RuntimeError):
            guard.adapt(lambda stage, path, lift=None, drag=None: None)
