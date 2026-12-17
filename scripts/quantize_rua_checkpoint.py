"""CPU-only conversion of the two verified public Fast-RUA weight shards.

Run after downloading the exact release, including tokenizer and processor.
Each stage publishes an output only after successful completion. Local model
files and converter tools are external dependencies, never bundled with results.
"""

import argparse
import json
import os
from pathlib import Path
from subprocess import check_output, run
from tempfile import TemporaryDirectory

from rua_revision.checkpoint import FILES, INPUT, RELEASE, REVISION, ROOT, LOCK, sha256

ARCHIVE = "87436fb8d5c089eb4949cb6cc5374108dfb30617b9f57cf4f886295cc4133499"
QUANTIZE = "8263167a283779e49cb215ecd472029710123e83f274c4c0dfd6907ab740773d"
BF16 = "Fast-RUA-27B-RL-BF16.gguf"


def task(args):
    root = args.runtime.resolve()
    base = root / "fast-rua"
    src = base / "hf"
    llama = root / "llama.cpp"
    tool = llama / "convert_hf_to_gguf.py"
    binary = root / "server/llama-quantize"
    py = base / "converter/bin/python"
    if sha256(root / "llama-b13171.tar.gz") != ARCHIVE or sha256(binary) != QUANTIZE:
        raise ValueError("Unexpected converter or quantizer release")
    if set(p.name for p in src.glob("*.safetensors")) != set(INPUT):
        raise ValueError("Expected exactly two shards")
    for name, sha in INPUT.items():
        if sha256(src / name) != sha:
            raise ValueError(name)
    cfg = json.loads((src / "config.json").read_bytes())["text_config"]
    tensors = json.loads((src / "model.safetensors.index.json").read_bytes())[
        "weight_map"
    ]
    if cfg.get("mtp_num_hidden_layers") != 0 or any(
        "mtp" in k.split(".") for k in tensors
    ):
        raise ValueError("Expected checkpoint without speculative head")
    model, projector = FILES
    env = dict(
        os.environ,
        CUDA_VISIBLE_DEVICES="-1",
        HF_HUB_OFFLINE="1",
        OMP_NUM_THREADS="4",
        OPENBLAS_NUM_THREADS="1",
        PYTHONNOUSERSITE="1",
        LD_LIBRARY_PATH=f"{binary.parent}:{args.cuda_libs.resolve()}",
    )
    env.pop("PYTHONPATH", None)
    env.pop("VIRTUAL_ENV", None)
    meta = {
        "source": RELEASE,
        "revision": REVISION,
        "input": INPUT,
        "inputs": {
            p.name: sha256(p)
            for p in sorted(src.iterdir())
            if p.is_file() and p.name not in INPUT and not p.name.startswith(".")
        },
        "release": "llama.cpp b13171",
        "archive_sha256": ARCHIVE,
        "quantize_sha256": QUANTIZE,
        "convert_hf_to_gguf_sha256": sha256(tool),
        "modules": {
            str(f.relative_to(llama)): sha256(f)
            for d in ("conversion", "gguf-py/gguf")
            for f in sorted((llama / d).rglob("*.py"))
        },
        "source_sha256": sha256(Path(__file__)),
        "config": ["bf16 --no-mtp", "mmproj f16", "Q4_K_M", 8],
        "environment": json.loads(
            check_output(
                [
                    str(py),
                    "-B",
                    "-c",
                    "import sys,json,importlib.metadata as m;print(json.dumps([sys.version.split()[0],{x.name:x.version for x in m.distributions()}]))",
                ],
                env=env,
            )
        ),
    }
    if args.audit:
        saved = json.loads(args.manifest.read_bytes())
        if saved != meta | {"weights": {name: sha256(base / name) for name in FILES}}:
            raise ValueError("Release, runtime or output mismatch")
        print("Verified converter, source, two shards and both files", flush=True)
        return
    if args.manifest.exists():
        raise FileExistsError(args.manifest)
    # Bind a resumed stage to this source and conversion environment.
    recipe = base / "recipe.json"
    if recipe.exists():
        if json.loads(recipe.read_bytes()) != meta:
            raise ValueError("Existing conversion has different provenance")
    else:
        with recipe.open("x") as stream:
            json.dump(meta, stream, indent=2, sort_keys=True)
    convert = [str(py), "-B", str(tool), str(src)]
    work = args.intermediate.resolve() if args.intermediate else base
    work.mkdir(parents=True, exist_ok=True)
    tasks = [
        (BF16, convert + ["--outtype", "bf16", "--no-mtp", "--outfile"]),
        (projector, convert + ["--mmproj", "--outtype", "f16", "--outfile"]),
        (model, [str(binary), str(work / BF16)]),
    ]
    for name, command in tasks:
        out = (work if name == BF16 else base) / name
        receipt = out.with_suffix(".gguf.sha256")
        if out.exists():
            if sha256(out) != receipt.read_text().strip():
                raise ValueError(f"Existing file differs: {out}")
            print("Already verified", name, flush=True)
            continue
        print("Begin", name, flush=True)
        with TemporaryDirectory(dir=out.parent) as scratch:
            tmp = Path(scratch) / name
            run(
                [*command, str(tmp), *(["Q4_K_M", "8"] if name == model else [])],
                env=env,
                check=True,
            )
            with tmp.open("rb") as stream:
                if stream.read(4) != b"GGUF":
                    raise ValueError(name)
            fingerprint = sha256(tmp)
            with receipt.open("x") as stream:
                stream.write(fingerprint + "\n")
            tmp.rename(out)
        print(name, fingerprint, flush=True)
    meta.update(weights={name: sha256(base / name) for name in FILES})
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    with args.manifest.open("x") as stream:
        json.dump(meta, stream, indent=2, sort_keys=True)
        stream.write("\n")
    print("Locked", args.manifest, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runtime", type=Path, default=ROOT / ".runtime")
    ap.add_argument(
        "--cuda-libs", type=Path, default=Path("/usr/local/cuda-12.8/lib64")
    )
    ap.add_argument("--manifest", type=Path, default=LOCK)
    ap.add_argument(
        "--intermediate",
        type=Path,
        help="Optional high-capacity scratch directory for BF16",
    )
    ap.add_argument("--audit", action="store_true")
    task(ap.parse_args())
