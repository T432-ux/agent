"""Replay two registered contact trajectories at their physical simulation speed."""

import argparse
from functools import lru_cache
import json
import lzma
import math
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw, ImageFont

import verify_rua_slide as audit
from rua_slide.experiment import Trial, manifest, cv2


MODES = ("repeat", "feedback")
LABELS = ("反复向中心推", "重看轮廓，重新选择接触点")
SIZE = (1360, 762)
STILL = 40
NAME = "new-steps-7"
INK = "#F5F7FC"
MUTED = "#ADBFD5"
GREEN = "#69E2CA"
GOLD = "#FFD083"
RED = "#FF978F"


@lru_cache
def font(size, bold=False):
    weight = "Bold" if bold else "Regular"
    return ImageFont.truetype(
        f"/usr/share/fonts/opentype/noto/NotoSansCJK-{weight}.ttc", size, index=2
    )


def get_pair(report):
    scored = audit.check(report, False)
    assert audit.read(report / "summary.json") == scored
    plan = audit.read(report / "protocol.json")["batches"]["new"]
    assert plan == manifest("new")
    index, case = next((i, c) for i, c in enumerate(plan["cases"]) if c["name"] == NAME)
    with lzma.open(report / audit.ARCHIVE, "rt") as f:
        group = next(x[2] for x in map(json.loads, f) if x[:2] == ["new", index])
    return case, [next(x for x in group if x["mode"] == m) for m in MODES]


def camera(case, record):
    with Trial(case) as w:
        assert w.state() == record["initial"]["object"]
        yield w.view(depth=False), w.state()
        for t in record["rows"]:
            assert w.advance(t["action"]) == (t["bottom"], t["top"])
            assert w.state() == t["object"] and w.read().tolist() == t["hand"]
            yield w.view(depth=False), w.state()


def frame(case, records, shots, outcomes, tick, length):
    img = Image.new("RGB", SIZE, "#0D1523")
    draw = ImageDraw.Draw(img)

    def label(x, y, s, n=22, c=INK, b=False, anchor="lm"):
        draw.text((x, y), s, font=font(n, b), fill=c, anchor=anchor)

    label(28, 42, "平推对齐实验", 34, INK, True)
    label(294, 44, "把彩色物体推到灰色轮廓上，位置和朝向都要对准", 24, MUTED)
    label(1332, 43, f"{tick / 20:04.2f}  /  {length / 20:.2f} 秒", 24, INK, True, "rm")
    for k, (r, (rgb, obj), out) in enumerate(
        zip(records, shots, outcomes, strict=True)
    ):
        x = 28 + 664 * k
        color = (GOLD, GREEN)[k]
        label(x, 100, LABELS[k], 26, color, True)
        count = sum(
            t["tick"] <= tick and "plan" in t for t in r["result"]["observations"]
        )
        done = tick >= len(r["rows"])
        if done:
            status = "对齐通过" if out["complete"] else "未通过"
            text = GREEN if out["complete"] else RED
        else:
            status = f"第 {count} 次推移"
            text = MUTED
        label(x + 640, 100, status, 23, text, True, "rm")
        panel = Image.fromarray(rgb).resize((640, 480), Image.Resampling.LANCZOS)
        img.paste(panel, (x, 129))
        goal = case["goal"]
        mm = 1000 * math.dist(obj[:2], goal[:2])
        deg = abs(math.degrees(audit.angle(obj[3] - goal[2])))
        label(x, 646, "中心偏差", 21, MUTED)
        label(x + 110, 645, f"{mm:.2f} mm", 27, GREEN if mm <= 8 else INK, True)
        label(x + 346, 646, "角度偏差", 21, MUTED)
        label(x + 456, 645, f"{deg:.2f}°", 27, GREEN if deg <= 8 else RED, True)
    draw.rectangle((28, 684, 1331, 688), fill="#324158")
    draw.rectangle((28, 684, 28 + int(1303 * tick / length), 688), fill=GREEN)
    label(28, 722, "通过条件   中心偏差 ≤ 8 mm，角度偏差 ≤ 8°，放稳后退回", 20)
    label(
        1332, 722, "MuJoCo  ·  20 Hz 仿真回放  ·  误差仅供评测", 20, MUTED, False, "rm"
    )
    return img


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=audit.REPORT)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    cv2.setNumThreads(1)
    case, records = get_pair(a.report)
    outcomes = [audit.physical(case, r) for r in records]
    assert [o["complete"] for o in outcomes] == [False, True]
    length = max(len(r["rows"]) for r in records)
    streams = [camera(case, r) for r in records]
    shots = [None, None]
    a.out.mkdir(exist_ok=False)
    file = a.out / "alignment.mp4"
    args = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-n",
        "-f",
        "rawvideo",
        "-s",
        f"{SIZE[0]}x{SIZE[1]}",
        "-pix_fmt",
        "rgb24",
        "-framerate",
        "20",
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-threads",
        "3",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "15",
        "-movflags",
        "+faststart",
        str(file),
    ]
    try:
        with subprocess.Popen(args, stdin=subprocess.PIPE) as enc:
            for tick in range(length + 1):
                for j, r in enumerate(records):
                    if tick <= len(r["rows"]):
                        shots[j] = next(streams[j])
                data = frame(case, records, shots, outcomes, tick, length).tobytes()
                enc.stdin.write(data)
            for _ in range(STILL):
                enc.stdin.write(data)
            enc.stdin.close()
            if enc.wait():
                raise RuntimeError("Encoding failed")
    finally:
        for s in streams:
            s.close()
    audit.store(
        a.out / "alignment.json",
        dict(
            case=case["name"],
            modes=MODES,
            sim_hz=20,
            final_hold_frames=STILL,
            frames=length + 1 + STILL,
            steps=[len(r["rows"]) for r in records],
            outcomes=outcomes,
            archive=audit.fingerprint(a.report / audit.ARCHIVE),
            sha256=audit.fingerprint(file),
        ),
    )
    print(outcomes)


if __name__ == "__main__":
    main()
