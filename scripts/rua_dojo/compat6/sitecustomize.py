"""Reserve RoboDojo's utils package before standalone Kit adds extensions."""

import os

if os.getenv("RUA_EVAL_ROOT") and os.getenv("RUA_COMPAT_ROOT"):
    import utils  # noqa: F401

    # Load cuRobo's CUDA bindings before Kit prepends its older copy.
    import cuda.bindings
    from cuda.core import LaunchConfig  # noqa: F401

    if cuda.bindings.__version__ != "12.9.11":
        raise SystemExit("Incorrect cuRobo runtime")
