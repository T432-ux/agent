"""Reuse the guard, return, interruption priority, new exposure and rebinding of the paired study."""

from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from time import monotonic_ns

import numpy as np
from PIL import Image

from rua_dojo.agent import serial
from rua_dojo.arm import Blocked
from rua_dojo_follow.photometry import detect, highlights
from rua_duplex.scheduler import Scheduler as Original
from rua_rebind.choice import Menu, DISPLAYS, GUIDE, Blocked as Unresolved, recall
from rua_revision.checkpoint import profile, endpoint
from rua_runs import store


def tiles(rgb, items):
    """Use the actual measured crops in exactly the same order as the button list."""
    source = Image.fromarray(rgb)
    canvas = Image.new("RGB", (96 * len(items), 96))
    for j, item in enumerate(items.values()):
        x, y, w, h = item.box
        r = int(max(w, h) * 0.8) + 4
        u, v = x + w // 2, y + h // 2
        patch = source.crop((u - r, v - r, u + r, v + r)).resize(
            (96, 96), Image.Resampling.LANCZOS
        )
        canvas.paste(patch, (j * 96, 0))
    buf = BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()


def packet(rgb, items, words, model, display):
    if display not in DISPLAYS:
        raise ValueError("Unknown representation")
    menu = Menu.read(items, words)
    guide = menu.text(words)
    content = []
    image = None
    if display == "tiles":
        image = tiles(rgb, items)
        uri = "data:image/png;base64," + b64encode(image).decode("ascii")
        content.append(dict(type="image_url", image_url=dict(url=uri)))
    content.append(dict(type="text", text=guide))
    body = dict(
        model=endpoint(profile(model))[0],
        messages=[
            dict(role="system", content=GUIDE),
            dict(role="user", content=content),
        ],
        temperature=0,
        seed=42,
        max_tokens=4,
        grammar="root ::= [BTUHX]\n",
        stream=True,
        stream_options={"include_usage": True},
    )
    return body, menu, sha256(image).hexdigest() if image else None


def decide(rgb, words, model, display, *, prior=None, sample=None):
    if sample is None:
        from rua_stream.decide import complete as sample
    result = dict(
        words=words,
        photo=sha256(rgb.tobytes()).hexdigest(),
        display=display,
        measurements={},
        current={},
        prior={},
        remembered=False,
        prior_photo=sha256(prior.tobytes()).hexdigest() if prior is not None else None,
        proposal=None,
        reason=None,
        notes=[],
    )
    try:
        items = detect(highlights(rgb))
        result["current"] = {k: p.dump() for k, p in items.items()}
        if display != "current" and prior is not None:
            initial = detect(highlights(prior))
            result["prior"] = {k: p.dump() for k, p in initial.items()}
            if recall(words, result["prior"], result["current"]):
                items, rgb = initial, prior
                result["remembered"] = True
        result["measurements"] = {k: p.dump() for k, p in items.items()}
        body, menu, image = packet(rgb, items, words, model, display)
        q = sample(body, profile(model))
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        if sha256(payload).hexdigest() != q["request_sha256"]:
            raise ValueError("Different request")
        result["notes"].append(
            dict(event="decision", tick=0, response=dict(image_sha256=image, **q))
        )
        choice = menu.interpret(q["text"], words)
        result["proposal"] = dict(operator=choice.operator, refs=list(choice.refs))
    except (Blocked, Unresolved) as exc:
        result["reason"] = str(exc)
    return json.loads(json.dumps(result, default=serial, allow_nan=False))


def worker(folder, tick, image, words, release, display, prior):
    start = monotonic_ns()
    with (folder / "change.npy").open("xb") as f:
        np.save(f, image, allow_pickle=False)
    response = decide(image, words, release, display, prior=prior)
    response.update(tick=tick, started=start, ready=monotonic_ns())
    temp = folder / "reply.tmp"
    store(temp, response)
    temp.rename(folder / "reply.json")
    return response


def launch(folder, tick, image, words, release, display, prior):
    store(folder / "submitted.json", dict(tick=tick, words=words, display=display))
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(worker, folder, tick, image, words, release, display, prior)
    finally:
        pool.shutdown(wait=False)


class Scheduler(Original):
    """Same timeline and camera checks, only the replacement request changes."""

    def __init__(self, release, folder, schedule, display, *, submit=None, **kwargs):
        if display not in DISPLAYS or schedule != "overlap":
            raise ValueError("Unknown revision experiment")
        self.prior = None

        def submit_observed(*args):
            return launch(*args, prior=self.prior)

        super().__init__(
            release,
            folder,
            schedule,
            "full",
            submit=submit or submit_observed,
            **kwargs,
        )
        self.display = display

    def next(self, obs, row):
        if self.tick == 0:
            self.prior = obs["vision"]["cam_head"]["color"].copy()
        return super().next(obs, row)
