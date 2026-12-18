"""Rebuild planning evidence from portable, lossless example frames. No model or network."""

import argparse
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rua_six_audit.grade import REPORT
from verify_rua_stage6 import load, portable

HERE = Path(__file__).resolve().parent


def verify(script, *args):
    path = HERE / (script + ".py")
    output = StringIO()
    with (
        patch.object(sys, "argv", [str(path), *map(str, args)]),
        redirect_stdout(output),
    ):
        try:
            runpy.run_path(str(path), run_name="__main__")
        except BaseException:
            print(output.getvalue()[-1800:], file=sys.stderr)
            raise
    print("verified", script, *([args[-1]] if "--planner" in args else []), flush=True)


def probes():
    import cv2
    import numpy as np
    from rua_intent_checks.cases import VIEWS

    with TemporaryDirectory(prefix="rua-frames-") as temp:
        for ref in VIEWS:
            rgb = cv2.imread(str(REPORT / f"views/planning-{ref:02d}.png"))
            assert rgb.shape == (480, 640, 3)
            folder = Path(temp) / f"{ref:03d}"
            folder.mkdir()
            np.savez(folder / "rgb-0028.npz", cam_head=rgb[:, :, ::-1])
        for module, groups in (
            ("constraints", ("upright", "clauses", "phrases", "facts", "pact")),
            ("horizon", ("horizon",)),
            ("gpu", ("pact", "endpoint", "spancheck")),
        ):
            for planner in groups:
                subfolder = planner + ("-gpu-probe" if module == "gpu" else "-probe")
                verify(
                    "probe_rua_" + module,
                    "--source",
                    temp,
                    "--report",
                    REPORT / subfolder,
                    "--planner",
                    planner,
                )
    for name in (
        "terms",
        "contract",
        "grounding",
        "crosscheck",
        "facets",
        "timeline",
        "sighting",
        "paired",
    ):
        verify("probe_rua_" + name)
    verify("verify_rua_sense")
    verify("report_rua_plans")
    verify("probe_rua_precontact")
    verify("probe_rua_holdout")
    verify("probe_rua_transit")
    verify("probe_rua_phrasing")
    verify("report_rua_materials")
    verify("probe_rua_location")
    verify("report_rua_crossing")
    verify("report_rua_clarified", "--validate-words")
    verify("report_rua_boundaries")


def main():
    if not __debug__:
        raise SystemExit("Assertions are required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cameras", type=Path, help="Extracted stage-six camera archives"
    )
    parser.add_argument(
        "--earlier", type=Path, help="Extracted stage-five camera archives"
    )
    parser.add_argument("--probes-only", action="store_true")
    args = parser.parse_args()
    if args.probes_only and (args.cameras or args.earlier):
        parser.error("Only the included views are used in this mode")
    with (
        patch("socket.socket.connect", side_effect=AssertionError("Offline study")),
        patch("socket.socket.connect_ex", side_effect=AssertionError("Offline study")),
    ):
        probes()
        if args.probes_only:
            return
        verify("report_rua_stage6")
        verify("media_rua_stage6", "--indices")
        verify("media_rua_stage6", "--examples")
        if args.earlier:
            for name in ("inhand", "lift"):
                verify(
                    "probe_rua_" + name, "--cameras", args.earlier, "--report", REPORT
                )
        if args.cameras:
            from report_rua_stage6 import labels

            total = 0
            for label in labels():
                data, results = load(label)
                count = portable(data, results, args.cameras)
                total += count
                print(label, count, "synchronized frames", flush=True)
            verify(
                "probe_rua_margins",
                "--local",
                args.cameras,
                *(["--earlier", args.earlier] if args.earlier else []),
            )
            verify("probe_rua_precontact", "--local", args.cameras)
            verify("probe_rua_holdout", "--local", args.cameras)
            verify("probe_rua_transit", "--cameras", args.cameras)
            verify("probe_rua_exposure", "--cameras", args.cameras)
            verify("report_rua_boundaries", "--cameras", args.cameras)
            verify("report_rua_materials", "--cameras", args.cameras)
            print(total, "synchronized frames reproduced")


if __name__ == "__main__":
    main()
