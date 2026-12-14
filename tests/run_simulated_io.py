"""Exercise fake G1 transports explicitly with synthetic feedback, never real recordings."""
from pathlib import Path
import sys
from unittest.mock import patch


def main():
    import pytest

    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent / "src"), str(tests.parent / "vendor/python")]
    import test_g1_backend
    from g1_simulated_feedback import simulated_feedback

    # This controlled subset uses FakeG1 or stubs the native transport in every control test.
    # Leave the default pytest suite and tests of actual recorded scenes unchanged.
    files = ("test_g1_backend.py", "test_g1_direct_control.py", "test_g1_manipulation.py")
    print("Synthetic G1 feedback only. No DDS connection, hardware or recording replay.", flush=True)
    with patch.object(test_g1_backend, "recorded_state", simulated_feedback):
        return pytest.main(["-q", "--tb=short", *(str(tests / name) for name in files)])


if __name__ == "__main__":
    raise SystemExit(main())
