"""Run paired role-selection tasks on two local code snapshots, one model, no hardware."""
from __future__ import annotations

import argparse
from pathlib import Path
import os
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from scripts import benchmark_visual_agent as bench


def sources(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for sub in ("scripts", "integrations/RPent/rpent", "integrations/RPent/robots/g1", "src/gpt_g1")
            for path in (folder / sub).rglob("*.py")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executor-python", type=Path, required=True)
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--localized", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    args.seed, args.suite, args.blocks = 19391, "choice", 4
    args.base_url, args.model = "http://127.0.0.1:18746/v1", "g1-qwen3vl-4b"
    bench._local_endpoint(args.base_url, args.model)
    variants = ("control", "localized")
    snapshots = {k: getattr(args, k).resolve(strict=True) for k in variants}
    roots = {k: args.output_dir.resolve() / f"feedback_{k}_{args.seed}" for k in variants}
    a, b = [sources(snapshots[k]) for k in variants]
    changed = {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
    if changed != {"integrations/RPent/robots/g1/toolkit.py", "integrations/RPent/robots/g1/robot_spec.py"}:
        raise ValueError(f"Expected only G1 caption wiring and wording to differ, found {changed}")
    if not args.resume and any(root.exists() for root in roots.values()):
        raise FileExistsError("Use fresh output paths or resume this same comparison")
    manifests = []
    for key in variants:
        root = roots[key]
        if args.resume:
            manifest = bench.read(root / "manifest.json")
            bench._verify_design(root, manifest)
            if any(manifest[k] != getattr(args, k) for k in ("seed", "suite", "blocks", "model")):
                raise ValueError("Resume requires the same design")
        else:
            manifest = bench._prepare(root, args)
        manifests.append(manifest)
        subprocess.run([str(args.executor_python.absolute()), "-B", "-c",
                        "from scripts.benchmark_visual_agent import preflight; from pathlib import Path; "
                        "import sys; preflight(Path(sys.argv[1]))", str(root)],
                       cwd=snapshots[key], env=dict(os.environ, PYTHONPATH="src:vendor/python"), check=True)
    if manifests[0] != manifests[1]:
        raise ValueError("Paired designs differ")
    for index, case in enumerate(manifests[0]["cases"]):
        for key in (variants if index % 2 == 0 else reversed(variants)):
            bench.RPENT = snapshots[key] / "integrations/RPent"
            result = bench.run_one(roots[key], case, "described", args)
            print(index + 1, key, case["name"], result["finish_status"], len(result["api_cycles"]), flush=True)
    for root in roots.values():
        bench.score(root)


if __name__ == "__main__":
    main()
