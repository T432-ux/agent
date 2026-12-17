"""A synchronized two-trial excerpt with the recorded, interrupted digital reply."""

import argparse
from bisect import bisect_right
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import wave

import numpy as np
from PIL import Image, ImageDraw

from capture_rua_echo import read_group, select, NAMES, FIRST, BLOCK
from rua_relative.protocol import digest, read
from rua_relative_video import write
from rua_runs import store

WIDTH, HEIGHT = 1440, 934
FPS = 20
RATE = 16000
BACK = "#0C1720"
TEXT = "#EFF6F5"
DIM = "#A0B6C1"
LINE = "#243641"
BLUE = "#78C9FA"
GREEN = "#6BE2BA"
GOLD = "#FFD17D"
VIOLET = "#B6ACFF"
DIR = {"U": "上", "D": "下"}


def clock(row):
    p = row["public"]
    anchor = next(k for k in p["audio"]["record"]["events"] if k["kind"] == "onset")[
        "at"
    ]
    return [(s - anchor) / 1e9 for s in p["timing"]["commands"]]


def view(root, meta, row, t, index):
    frame = meta["frames"][t - FIRST]
    if frame["tick"] != t:
        raise ValueError("Image/command mismatch")
    with Image.open(root / meta["name"] / f"{t:04d}.png") as original:
        img = original.crop((0, 0, 480, 360)).resize(
            (660, 495), Image.Resampling.LANCZOS
        )
        side = original.crop((480, 0, 960, 360)).resize(
            (172, 129), Image.Resampling.LANCZOS
        )
    overlay = ImageDraw.Draw(img)
    overlay.rounded_rectangle((11, 351, 187, 484), 4, fill=LINE)
    img.paste(side, (13, 353))
    p = row["public"]
    s = row["score"]
    accent = GREEN if not index else BLUE
    seen = [a for a in p["update"]["slides"] if a["tick"] <= t]
    if seen:
        path = [
            tuple(int(round(c * 1.375)) for c in point["latest"])
            for point in meta["frames"][: t - FIRST + 1]
            if point["latest"]
        ]
        if len(path) > 1:
            last = seen[0]["tick"] - s["change"]
            x, y = path[0]
            xf, yf = path[last]
            sign = 1 if yf > y else -1
            x0 = x - 49
            for col, width in [("#F4F6FF", 7), ("#0A5449", 4)]:
                overlay.line((x0, y, x0, yf), fill=col, width=width)
                overlay.line(
                    (x0 - 7, yf - 9 * sign, x0, yf, x0 + 7, yf - 9 * sign),
                    fill=col,
                    width=width,
                )
        label = "   ".join(
            f"第{j + 1}次向{DIR[s['direction']]}" for j, s in enumerate(seen)
        )
        overlay.rounded_rectangle(
            (15, 14, 151 + 124 * (len(seen) - 1), 53), 7, fill=BACK
        )
        write(overlay, 29, 33, label, 19, accent, True)
    if frame["goal"] is not None:
        x, y = [round(c * 1.375) for c in frame["goal"]]
        for k, c in [(7, "#F7FAF8"), (4, "#6435AD")]:
            overlay.ellipse((x - 30, y - 30, x + 30, y + 30), outline=c, width=k)
    return img


def caption(row, t):
    p = row["public"]
    score = row["score"]
    if t >= len(p["commands"]) - 1:
        return "已放稳   ·   末态偏差 %.2f 毫米" % score["error"]
    if t >= score["dispatched"]:
        return "按第一次运动，向" + DIR[score["observed"][0]] + "放置 16 厘米"
    if t >= p["request"]["tick"]:
        return "继续夹持，等待模型读完改口"
    if t >= score["change"]:
        return "已保持夹持，持续观察绿色方块"
    if t >= p["audio"]["schedule"]["reply"]:
        return "机器人开始回应"
    return "按原指令取黄色圆柱"


def audio(data, meta, row, begin, total):
    r = row["public"]["audio"]["record"]
    onset = next(x for x in r["events"] if x["kind"] == "onset")
    # Play the captured PCM sequence once, aligned to the detected event.
    excitation = onset["index"] * BLOCK
    raw = np.zeros(total * RATE // FPS, dtype=np.float64)
    channels = {}
    idx = round(excitation + begin * RATE)
    for k, w in (("input", 0.85), ("reply", 0.42)):
        track = np.fromfile(data / (k + ".s16"), dtype="<i2")
        if idx < 0 or track.size < idx:
            raise ValueError("Missing digital track")
        sample = track[idx : idx + len(raw)]
        if track[:idx].any() or track[idx + len(raw) :].any():
            raise ValueError("Would trim speech")
        channels[k] = sha256(track.tobytes()).hexdigest()
        raw[: len(sample)] += sample * w
    if not raw.any():
        raise ValueError("Expected audible audio")
    return np.clip(raw, -32768, 32767).astype("<i2"), channels


def compose(data, meta, rows, clocks, begin, i, total, samples):
    now = begin + i / FPS
    ticks = [max(FIRST, bisect_right(t, now) - 1) for t in clocks]
    img = Image.new("RGB", (WIDTH, HEIGHT), BACK)
    d = ImageDraw.Draw(img)
    write(d, 46, 40, "AGENT-RUA     /     04     语音与运动", 19, GREEN, True)
    write(d, 46, 93, "同一句改口，落点为什么相反？", 40, TEXT, True)
    write(
        d,
        1392,
        44,
        "双路仿真回放     ·     通用 4B     ·     20 Hz",
        20,
        DIM,
        False,
        "rm",
    )
    write(d, 1392, 95, "检测到新语音  %+.2f 秒" % now, 23, TEXT, False, "rm")
    for j, (r, t, m) in enumerate(zip(rows, ticks, meta["rows"], strict=True)):
        x = 46 + 688 * j
        color = GREEN if not j else BLUE
        d.rounded_rectangle((x, 144, x + 660, 198), 9, fill="#172A36")
        write(
            d, x + 18, 170, ("A", "B")[j] + "   /   " + caption(r, t), 23, color, True
        )
        img.paste(view(data, m, r, t, j), (x, 211))
        s = r["score"]
        marker = (
            f"插话至保持 {s['clock']['onset_to_hold_ms']:.0f} 毫秒    ·    旧动作 {s['clock']['stale_changes']} 条"
            if t >= s["change"]
            else "绿色方块已放好"
        )
        write(d, x, 740, marker, 20, DIM)
        text = (
            "实时跟踪中"
            if t < s["dispatched"]
            else f"插话后 {clocks[j][s['dispatched']]:.2f} 秒恢复"
        )
        write(d, x + 660, 740, text, 20, DIM, False, "rm")
    d.line((46, 773, 1394, 773), fill=LINE, width=2)
    if now < 0:
        message = "原要求   把黄色圆柱放在绿色方块上方 12 厘米处"
        shade = TEXT
    elif now < 2.75:
        message = "用户改口   “按它第一次移动的方向，距离是十六厘米。”"
        shade = GOLD
    elif not all(t >= r["public"]["request"]["read"] for r, t in zip(rows, ticks)):
        message = "绿色方块已折返。两次实验的第一次移动方向相反。"
        shade = TEXT
    else:
        message = "两边都答了“第一次、16 厘米”，相机分别测出向下和向上"
        shade = GOLD
    write(d, 46, 816, message, 27, shade, True)
    write(
        d,
        46,
        870,
        "绿色箭头标出首次移动方向，紫圈标出控制器选择的落点。画面标注只用于回看。",
        20,
        DIM,
    )
    # Real PCM samples, shown over the same one-second window for both trials.
    for j in range(56):
        centre = int(i * RATE / FPS) + (j - 42) * 200
        a = samples[max(0, centre) : max(0, centre + 200)].astype(float)
        level = min(30, 1 + round(float(np.abs(a).max()) / 750)) if a.size else 1
        x = 1108 + 5 * j
        d.line(
            (x, 833 - level, x, 833 + level),
            fill=GOLD if j <= 42 and level > 1 else DIM,
            width=3,
        )
    d.rectangle((46, 908, 1394, 911), fill=LINE)
    d.rectangle((46, 908, 46 + round(i * 1348 / (total - 1)), 911), fill=GREEN)
    return img


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--frames", type=Path, required=True)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    data = a.frames
    group = read_group(a.raw)
    meta = read(data / "measurements.json")
    rows = [r for _, r in select(group)]
    if (
        meta["group"] != digest(group)
        or meta["first"] != FIRST
        or any(
            key != v["name"]
            or v["record"] != digest(r)
            or len(v["frames"]) != len(r["public"]["commands"]) - FIRST
            for key, v, r in zip(NAMES, meta["rows"], rows, strict=True)
        )
    ):
        raise ValueError("Missing or changed paired episode")
    clocks = list(map(clock, rows))
    begin = max(c[FIRST] for c in clocks)
    total = round((max(c[-1] for c in clocks) + 2 - begin) * FPS)
    samples, keys = audio(data, meta, rows[0], begin, total)
    record = dict(
        examples=[r["record"] for r in meta["rows"]],
        source=meta["group"],
        frames=total,
        exposure=sha256((data / "measurements.json").read_bytes()).hexdigest(),
        audio=keys,
        fps=FPS,
        begin=begin,
        first=FIRST,
        preview=round((1.72 - begin) * FPS),
    )
    path = a.out / "order.mp4"
    if a.check:
        if read(a.out / "record.json") != dict(
            record, mp4=sha256(path.read_bytes()).hexdigest()
        ):
            raise ValueError("Wrong clip")
        print("verified", total, keys["input"])
        return
    a.out.mkdir(parents=True, exist_ok=True)

    def build(i):
        return compose(data, meta, rows, clocks, begin, i, total, samples)

    if a.preview:
        for i in (0, record["preview"], total - 2):
            build(i).save(a.out / f"step-{i}.png")
        return
    with TemporaryDirectory() as root:
        snd = Path(root) / "voice.wav"
        with wave.open(str(snd), "wb") as dst:
            dst.setparams((1, 2, RATE, 0, "NONE", "raw"))
            dst.writeframes(samples.tobytes())
        command = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-n",
            "-f",
            "rawvideo",
            "-s",
            f"{WIDTH}x{HEIGHT}",
            "-pix_fmt",
            "rgb24",
            "-framerate",
            str(FPS),
            "-i",
            "-",
            "-i",
            str(snd),
            "-c:v",
            "libx264",
            "-threads",
            "3",
            "-preset",
            "fast",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            str(path),
        ]
        with subprocess.Popen(command, stdin=subprocess.PIPE) as pipe:
            for t in range(total):
                frame = build(t)
                if t == record["preview"]:
                    frame.save(a.out / "motion.png")
                pipe.stdin.write(frame.tobytes())
            pipe.stdin.close()
            if pipe.wait() != 0:
                raise RuntimeError("Video encoding failed")
    record["mp4"] = sha256(path.read_bytes()).hexdigest()
    store(a.out / "record.json", record)
    print("assembled", total, path)


if __name__ == "__main__":
    main()
