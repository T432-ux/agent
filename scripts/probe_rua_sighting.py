"""Use the identical 38 before/after cases, now with a dedicated grasp question."""

import argparse
from probe_rua_timeline import run


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions are required")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    for flag in ("--register", "--generate", "--resume"):
        group.add_argument(flag, action="store_true")
    parser.set_defaults(planner="sighting", images=None)
    run(parser.parse_args())
