"""Explicit CPU tensor placement for a co-resident simulator and 27B model.

LLAMA_ARG_OVERRIDE_TENSOR is the llama.cpp option for --override-tensor.
The normal model launcher still checks the executable, weights and argv.
Read only the two deployment switches from the identified local process.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path

KEY = "LLAMA_ARG_OVERRIDE_TENSOR"
UNIFIED = "GGML_CUDA_ENABLE_UNIFIED_MEMORY"
SPLITS = {
    16: r"^blk\.([0-9]|1[0-5])\.=CPU",
    18: r"^blk\.([0-9]|1[0-7])\.=CPU",
    20: r"^blk\.([0-9]|1[0-9])\.=CPU",
    22: r"^blk\.([0-9]|1[0-9]|2[01])\.=CPU",
}


def placement(layers):
    if type(layers) is not int or layers not in SPLITS:
        raise ValueError("Unsupported CPU allocation")
    return {
        "cpu_blocks": layers,
        "option": KEY,
        "pattern": SPLITS[layers],
        "unified_memory": "0",
        "checker": sha256(Path(__file__).read_bytes()).hexdigest(),
    }


def configured(env):
    if not env.get(KEY):
        return None
    for layers, pattern in SPLITS.items():
        if env[KEY] == pattern and env.get(UNIFIED) == "0":
            return placement(layers)
    raise ValueError("Unregistered tensor placement or mixed allocation modes")


def live(service):
    pid = int(service.with_name("llama.pid").read_text())
    proc = Path("/proc") / str(pid)
    details = json.loads(service.read_bytes())
    if (proc / "cmdline").read_bytes().decode().split("\0")[1:] != [
        *details["server_args"],
        "",
    ]:
        raise ValueError("Unexpected service")
    opts = {}
    for token in (proc / "environ").read_bytes().split(b"\0"):
        k, _, v = token.partition(b"=")
        if k in (KEY.encode(), UNIFIED.encode()):
            opts[k.decode()] = v.decode()
    setting = configured(opts)
    if not setting or setting != configured(os.environ):
        raise ValueError("Server does not have the declared CPU layout")
    return setting


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pattern", type=int, choices=sorted(SPLITS))
    mode.add_argument("--server", type=Path)
    parser.add_argument("--protocol", type=Path)
    parser.add_argument("--record", type=Path)
    a = parser.parse_args()
    if a.pattern:
        print(SPLITS[a.pattern])
        return
    record = live(a.server)
    if a.protocol:
        spec = json.loads(a.protocol.read_bytes())["protocol"]
        if (
            spec.get("tensor_placement") != record
            or spec["profile"] not in ("27b", "fast")
            or spec["software"]["simulator"]["unified_memory"] != "0"
        ):
            raise ValueError("Unregistered CPU mode")
    if a.record:
        with a.record.open("x") as f:
            json.dump(record, f, indent=2)
            f.write("\n")
    print(record)


if __name__ == "__main__":
    main()
