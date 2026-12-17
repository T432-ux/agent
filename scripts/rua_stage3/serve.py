"""Verify and launch the handoff llama.cpp build on loopback with its original arguments."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / ".runtime"
SERVER_KEYS = ("model", "revision", "server", "server_args", "server_binary", "weights")


def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 << 20), b""):
            h.update(block)
    return h.hexdigest()


def verify_live(server_file):
    """Bind the Linux run to the local service started by this launcher."""
    saved = json.loads(server_file.read_bytes())
    baseline = json.loads((ROOT / "runs/g1_baseline_20261214/provenance.json").read_bytes())
    if any(saved[key] != baseline[key] for key in SERVER_KEYS):
        raise ValueError("Server metadata differs from the handoff")
    pid = int(server_file.with_name("llama.pid").read_text())
    process = Path("/proc") / str(pid)
    options = saved["server_args"]
    args = (process / "cmdline").read_bytes().decode().split("\0")
    if args[1:] != [*options, ""] or sha256(process / "exe") != saved["server_binary"]:
        raise ValueError("Live llama-server executable or arguments differ")
    for name, expected in saved["weights"].items():
        if sha256(process / "cwd" / name) != expected:
            raise ValueError(f"Live weight file differs: {name}")
    opener = build_opener(ProxyHandler({}))
    base = "http://127.0.0.1:18746"
    with opener.open(base + "/health", timeout=5) as response:
        if response.status != 200:
            raise RuntimeError("Model service unavailable")
    with opener.open(base + "/v1/models", timeout=5) as response:
        models = json.load(response)["data"]
    if [model["id"] for model in models] != [options[options.index("--alias") + 1]]:
        raise ValueError("The local endpoint does not advertise the frozen model")
    return {key: saved[key] for key in SERVER_KEYS}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New directory for process metadata")
    parser.add_argument("--server", type=Path, default=RUNTIME / "server/llama-server")
    parser.add_argument("--weights", type=Path, default=RUNTIME / "qwen3vl")
    parser.add_argument("--cuda-libs", type=Path, default=Path("/usr/local/cuda-12.8/lib64"))
    parser.add_argument("--executor", type=Path, default=ROOT / ".venv/bin/python")
    parser.add_argument("--planner", type=Path, default=ROOT / ".venv-rpent/bin/python")
    args = parser.parse_args()
    out, server, weights = args.out.resolve(), args.server.resolve(), args.weights.resolve()
    base = json.loads((ROOT / "runs/g1_baseline_20261214/provenance.json").read_bytes())
    meta = {k: base[k] for k in SERVER_KEYS}
    for path, expected in [
        (server, meta["server_binary"]),
        *((weights / k, v) for k, v in meta["weights"].items()),
    ]:
        if sha256(path) != expected:
            raise ValueError(f"File differs from the frozen handoff: {path}")
    options = meta["server_args"]
    if "--offline" not in options or options[options.index("--host") + 1] != "127.0.0.1":
        raise ValueError("The benchmark requires a loopback-only offline server")
    env = dict(os.environ, LD_LIBRARY_PATH=f"{server.parent}:{args.cuda_libs.resolve()}", CUDA_VISIBLE_DEVICES="0")
    meta["version_output"] = subprocess.check_output(
        [server, "--version"], env=env, stderr=subprocess.STDOUT, text=True
    )
    meta["device"] = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=name,compute_cap,driver_version,memory.total", "--format=csv"], text=True
    ).strip()
    meta["head"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    meta["executor_python"] = subprocess.check_output([args.executor, "-V"], text=True).strip()
    meta["rpent_python"] = subprocess.check_output([args.planner, "-V"], text=True).strip()
    meta["libraries"] = {
        p.name: sha256(p) for p in sorted(server.parent.glob("*.so*")) if p.is_file() and not p.is_symlink()
    }
    out.mkdir(parents=True)
    (out / "server.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf8")
    (out / "llama.pid").write_text(str(os.getpid()) + "\n", encoding="ascii")
    print("Verified handoff weights and server binary", meta["device"], flush=True)
    os.chdir(weights)
    os.execve(server, [str(server), *options], env)


if __name__ == "__main__":
    main()
