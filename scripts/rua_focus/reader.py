"""A separate loopback-only CPU reviewer for off-line paired decisions."""

import argparse
import json
import os
from pathlib import Path
import sys
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from rua_transfer.serve_models import check_weights, sha256  # noqa:E402
from rua_revision import checkpoint  # noqa:E402
from rua_runs import store  # noqa:E402

PORT = 18763
ALIAS = "rua-review-cpu"


def version(model):
    conf = checkpoint.spec(model)
    args = conf["server_args"]
    for flag, value in (("--port", str(PORT)), ("--alias", ALIAS), ("-ngl", "0")):
        args[args.index(flag) + 1] = value
    args.extend(["--device", "none", "--no-mmproj-offload", "--threads-batch", "6"])
    return conf


def verify(model, folder):
    cfg = version(model)
    if json.loads((folder / "server.json").read_bytes()) != cfg:
        raise ValueError("Reviewer changed")
    proc = Path("/proc") / str(int((folder / "llama.pid").read_text()))
    args = (proc / "cmdline").read_bytes().decode().split("\0")
    if (
        args[1:] != [*cfg["server_args"], ""]
        or sha256(proc / "exe") != cfg["server_binary"]
    ):
        raise ValueError("Different executable or offload")
    with build_opener(ProxyHandler({})).open(
        f"http://127.0.0.1:{PORT}/v1/models", timeout=5
    ) as r:
        if [m["id"] for m in json.load(r)["data"]] != [ALIAS]:
            raise ValueError("Different review endpoint")


def ask(body):
    import decide

    if body["model"] != ALIAS or "focus-cpu" in decide.PROFILES:
        raise ValueError("Wrong reader")
    # The same transport, request hashing and completion criteria as the actor.
    decide.PROFILES["focus-cpu"] = (ALIAS, PORT)
    try:
        return decide.complete(body, "focus-cpu", timeout=180)
    finally:
        del decide.PROFILES["focus-cpu"]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", choices=checkpoint.PROFILES, required=True)
    ap.add_argument(
        "--server", type=Path, default=ROOT / ".runtime/server/llama-server"
    )
    ap.add_argument("--weights", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    cfg = version(a.model)
    exe = a.server.resolve()
    weights = a.weights.resolve()
    check_weights(cfg, weights)
    if sha256(exe) != cfg["server_binary"]:
        raise ValueError("Unknown binary")
    opts = cfg["server_args"]
    if opts[opts.index("--host") + 1] != "127.0.0.1" or "--offline" not in opts:
        raise ValueError("Local use only")
    a.out.mkdir()
    store(a.out / "server.json", cfg)
    (a.out / "llama.pid").write_text(str(os.getpid()))
    env = dict(
        os.environ,
        CUDA_VISIBLE_DEVICES="-1",
        LD_LIBRARY_PATH=f"{exe.parent}:/usr/local/cuda-12.8/lib64",
    )
    os.chdir(weights)
    os.execve(exe, [str(exe), *opts], env)


if __name__ == "__main__":
    main()
