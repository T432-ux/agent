"""Launch the official transport, binding an ephemeral loopback port."""

import argparse
import asyncio
import json
from pathlib import Path

import yaml
from client_server.ws.model_server import PolicyServer, PolicyServerConfig
from .model import Model


async def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profile", choices=("probe", "4b", "27b", "fast"), required=True)
    ap.add_argument("--root", type=Path, required=True)
    a = ap.parse_args()
    cfg = yaml.safe_load(Path(__file__).with_name("deploy.yml").read_bytes())
    cfg.update(ckpt_name=a.profile, log_root=str(a.root))
    model = Model(cfg)
    server = PolicyServer(model, PolicyServerConfig(host="127.0.0.1", port=0))
    await server.start()
    temp = a.root / "bound.tmp"
    temp.write_text(
        json.dumps(
            dict(
                url=server.url,
                profile=a.profile,
                reaction=model.reaction,
                display=model.display,
            )
        )
        + "\n"
    )
    temp.rename(a.root / "bound.json")
    await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
