"""Replay an archived interruption pair with synchronized digital audio and MuJoCo.

The clock is relative to the first audible input packet of the correction.
The request text on screen is evaluation-only. No inference or audio hardware.
"""

import argparse
from bisect import bisect_right
from collections import deque
from functools import lru_cache
from hashlib import sha256
import json
import lzma
from math import ceil
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from verify_rua_voice import ARCHIVE, LEVEL, PERIOD, REPORT, score

if not __debug__:
    raise RuntimeError("Replay requires assertions")

SCRIPTS = Path(__file__).resolve().parent
sys.path[:0] = [str(SCRIPTS / f"rua_{name}") for name in ("voice", "stream")]
HZ = 20
FRAME = 1_000_000_000 // HZ
PREROLL = 2_200_000_000
PAD = 2_000_000_000
RATE = 16000
SIZE = (1080, 724)
INK = "#F1F5F9"
MUTED = "#A6BDD1"
TEAL = "#5AE1C0"
GOLD = "#FBC871"
RED = "#FF918C"
PHASES = {
    "idle": "等待决策",
    "hold": "保持",
    "approach": "靠近",
    "descend": "下降",
    "close": "夹紧",
    "lift": "抬起",
    "carry": "搬运",
    "lower": "放下",
    "listening": "暂停并听取指令",
    "release": "松开",
    "clear": "抬手",
    "withdraw": "撤回",
}


def read_pair(report, index):
    source = report / ARCHIVE
    archive_hash = sha256(source.read_bytes()).hexdigest()
    assert archive_hash == (report / (ARCHIVE + ".sha256")).read_text().split()[0]
    labels = json.loads((report / "summary.json").read_text())["batches"]
    names = ["endpoint-new-27b-b", "barge-new-27b-b"]
    pair = {}
    with lzma.open(source, "rt") as f:
        for line in f:
            name, m, rows = json.loads(line)
            if name not in names:
                continue
            assert name not in pair
            case, rec = m["cases"][index], rows[index]
            metrics = score(case, rec, m["version"])
            assert case["family"] == "tray" and metrics["overlap"]
            assert metrics == labels[name]["rows"][index]
            pair[name] = case, rec, metrics
    a, b = (pair[n] for n in names)
    assert a[0] == b[0]
    return a[0], [x[1:] for x in (a, b)], archive_hash


def packets(case, rec, synth):
    """Reconstruct each block including the response prefix retained before cutoff."""
    from channel import digest
    from synth import ACK

    data = rec["audio"]
    clips = {
        digest(x): x.reshape(-1, 320)
        for x in [synth(ACK)]
        + [
            synth(case[key], case["voice"], case["speed"])
            for key in ("first", "follow")
        ]
    }
    incoming = deque(data["injections"])
    cutoffs = {x["index"]: x["dropped"] for x in data["events"] if x["dropped"]}
    queues = {"input": deque(), "reply": deque()}
    zero = np.zeros(320, dtype="<i2")
    blocks = data["blocks"]
    pcm = np.zeros((len(blocks), 320, 2), dtype="<i2")
    for i, block in enumerate(blocks):
        while incoming and incoming[0]["at"] <= block["read"]:
            start = incoming.popleft()
            queue = queues[start["kind"]]
            assert not queue and len(clips[start["digest"]]) == start["blocks"]
            queue.extend(clips[start["digest"]])
        for n, (kind, key) in enumerate((("input", "input"), ("reply", "output"))):
            queue = queues[kind]
            if n:
                assert bool(queue) == (block[key] is not None)
            samples = queue.popleft() if queue else zero
            assert digest(samples) == (block[key] or digest(zero))
            pcm[i, :, n] = samples
        if i in cutoffs:
            assert len(queues["reply"]) == cutoffs[i]
            queues["reply"].clear()
    assert not incoming
    injection = data["injections"][-1]["at"]
    anchor = next(
        i
        for i, x in enumerate(blocks)
        if x["read"] >= injection and x["level"] >= LEVEL
    )
    return pcm, anchor, blocks[anchor]["due"] - PERIOD


def render_positions(case, rec, anchor):
    from world import Layout, World

    views = []
    with World(Layout.parse(case["layout"])) as world:
        for t in rec["ticks"]:
            assert world.clock == t["tick"]
            assert (
                world.read().tolist() == t["actual"]
                and world.truth().tolist() == t["poses"]
            )
            if t["captured"] >= anchor - PREROLL - FRAME * 2:
                views.append(
                    (t["captured"] - anchor, Image.fromarray(world.view(depth=False)))
                )
            world.step(t["command"])
    assert views[0][0] <= -PREROLL
    return [x[0] for x in views], [x[1] for x in views]


def prepare(case, rec, metrics, synth):
    pcm, anchor, zero = packets(case, rec, synth)
    start = anchor - PREROLL // PERIOD
    assert start >= 0
    offset = rec["audio"]["injections"][-1]["at"]
    onset, final = [
        x["at"] - zero
        for x in rec["audio"]["events"]
        if x["kind"] in ("onset", "final") and x["at"] >= offset
    ]
    hold = next(
        t["issued"] - zero
        for t in rec["ticks"]
        if t["issued"] - zero >= onset
        and (t["phase"] in ("listening", "hold") or t["blocked"])
    )
    assert round(hold / 1e6, 3) == metrics["input_to_hold_ms"]
    old = [
        t["issued"] - zero
        for t in rec["ticks"]
        if onset <= t["issued"] - zero < hold
        and not t["blocked"]
        and t["phase"] not in ("listening", "hold")
    ]
    assert len(old) == metrics["old_commands"]
    times, frames = render_positions(case, rec, zero)
    return dict(
        times=times,
        frames=frames,
        metrics=metrics,
        end=rec["ticks"][-1]["done"] - zero,
        hold=hold,
        old=old,
        onset=onset,
        final=final,
        pcm=pcm[start:].reshape(-1, 2),
        phase=[
            (t["issued"] - zero, "保持" if t["blocked"] else PHASES[t["phase"]])
            for t in rec["ticks"]
        ],
        zero=zero,
    )


def soundtrack(a, b, size, path):
    """One common digital input in both ears. Replies remain local to their side."""
    tracks = []
    for rec in (a, b):
        x = rec["pcm"]
        assert len(x) <= size
        tracks.append(np.pad(x, ((0, size - len(x)), (0, 0))).astype(float))
    assert np.array_equal(tracks[0][:, 0], tracks[1][:, 0])
    mix = np.stack([0.68 * x[:, 0] + 0.30 * x[:, 1] for x in tracks], axis=1)
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, RATE, size, "NONE", "not compressed"))
        out.writeframes(np.rint(mix).astype("<i2").tobytes())


@lru_cache(maxsize=24)
def font(size, bold=False):
    weight = "Bold" if bold else "Regular"
    return ImageFont.truetype(
        f"/usr/share/fonts/opentype/noto/NotoSansCJK-{weight}.ttc", size, index=2
    )


def frame(case, pair, now):
    im = Image.new("RGB", SIZE, "#0C1420")
    draw = ImageDraw.Draw(im)

    def say(x, y, s, size=18, color=INK, bold=False, right=False):
        draw.text(
            (x, y), s, fill=color, font=font(size, bold), anchor="rm" if right else "lm"
        )

    say(40, 32, "AGENT-RUA    /    中文语音实验    ·    27B", 17, MUTED, True)
    say(1040, 32, f"相对插话    {now / 1e9:+.2f} s", 18, MUTED, right=True)
    say(40, 79, case["first"].rstrip("。"), 28, INK, True)
    say(
        1040,
        79,
        ("插话原文    " + case["follow"].rstrip("。"))
        if now >= 0
        else "夹持后插入第二句",
        25,
        GOLD if now >= 0 else MUTED,
        True,
        True,
    )
    for n, side in enumerate(pair):
        m = side["metrics"]
        x = 40 + 520 * n
        accent = TEAL if n else GOLD
        label = "检测到新语音时暂停" if n else "等最终转写后暂停"
        ended = now >= side["end"]
        held = now >= side["hold"]
        phase = next(p for stamp, p in reversed(side["phase"]) if stamp <= now)
        say(x, 133, label, 22, accent, True)
        say(x + 480, 133, "已结束" if ended else phase, 19, INK, False, True)
        i = bisect_right(side["times"], now) - 1
        assert i >= 0
        im.paste(side["frames"][i], (x, 158))
        if ended:
            msg = (
                "正确放入新托盘"
                if m["success"]
                else (
                    "放错托盘，误报完成"
                    if m["false_confirmation"]
                    else "接触后中断，未完成"
                )
            )
            draw.rounded_rectangle((x + 13, 462, x + 467, 505), 7, fill="#101C2C")
            say(x + 28, 483, msg, 20, TEAL if m["success"] else RED, True)
        value = (
            f"{m['input_to_hold_ms']:.1f} ms"
            if held
            else ("计时中" if now >= 0 else "—")
        )
        count = str(bisect_right(side["old"], now)) if now >= side["onset"] else "—"
        say(x, 551, "输入至保持", 17, MUTED)
        say(x + 112, 551, value, 21, accent, True)
        say(x + 311, 551, "检测后旧指令", 17, MUTED)
        say(x + 480, 551, count, 21, INK, True, True)
        stamp = side["hold"]
        draw.rounded_rectangle((x, 580, x + 480, 587), 3, fill="#283649")
        if now > 0:
            draw.rectangle(
                (x, 580, x + int(480 * min(1, now / 1.6e9, stamp / 1.6e9)), 587),
                fill=accent,
            )
        say(x, 618, "最终转写", 17, MUTED)
        say(
            x + 108,
            618,
            m["transcripts"][-1]
            if now >= side["final"]
            else ("识别中" if now >= 0 else "—"),
            20,
        )
    draw.line((40, 655, 1040, 655), fill="#283649", width=2)
    say(
        40,
        687,
        "按同一有声包对齐   ·   左右声道分别播放两组回复   ·   20 Hz 仿真重放",
        17,
        MUTED,
    )
    say(1040, 687, "计时条上限 1.6 s", 16, MUTED, right=True)
    return im


def make(report, index, synth, path):
    case, source, archive = read_pair(report, index)
    pair = [prepare(case, r, m, synth) for r, m in source]
    frames = ceil((max(x["end"] for x in pair) + PAD + PREROLL) / FRAME)
    with TemporaryDirectory() as d:
        wav = Path(d) / "paired.wav"
        soundtrack(*pair, frames * (RATE // HZ), wav)
        with subprocess.Popen(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-n",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-s",
                f"{SIZE[0]}x{SIZE[1]}",
                "-r",
                str(HZ),
                "-i",
                "-",
                "-i",
                str(wav),
                "-c:v",
                "libx264",
                "-crf",
                "17",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "112k",
                "-movflags",
                "+faststart",
                str(path),
            ],
            stdin=subprocess.PIPE,
        ) as enc:
            for i in range(frames):
                enc.stdin.write(frame(case, pair, i * FRAME - PREROLL).tobytes())
            enc.stdin.close()
            if enc.wait() != 0:
                raise RuntimeError("ffmpeg failed")
    meta = dict(
        archive_sha256=archive,
        case=case["name"],
        index=index,
        fps=HZ,
        frames=frames,
        preroll_ms=PREROLL // 1_000_000,
        video_sha256=sha256(path.read_bytes()).hexdigest(),
        results=[x["metrics"] for x in pair],
    )
    path.with_suffix(".json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
    )


def main():
    from synth import renderer

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--speech", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(exist_ok=False)
    synth = renderer(args.speech)
    for i, name in ((3, "redirect"), (8, "mistake")):
        make(args.report, i, synth, args.out / (name + ".mp4"))


if __name__ == "__main__":
    main()
