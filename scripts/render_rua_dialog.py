"""Retain the policy's real waiting times when presenting the first correction trial."""

import argparse
from bisect import bisect_right
from functools import lru_cache
from hashlib import sha256
from math import ceil
from pathlib import Path
import subprocess

from rua_runs import store
from verify_rua_dialog import load_lines, read, score

FPS = 25
W, H = 1540, 1000
LENSES = ("cam_head", "cam_left_wrist", "cam_right_wrist")
PANEL = ("#101922", "#17242e", "#f2f6f6", "#a4b6c1", "#65e3bf")
INK, SOFT, WHITE, MUTED, GREEN = PANEL
TERMS = {
    "approach": "靠近目标",
    "lower": "下降",
    "close": "闭合夹爪",
    "lift": "抬起积木",
    "carry": "搬运",
    "deposit": "落到支撑面",
    "release": "松开夹爪",
    "withdraw": "撤回夹爪",
    "reset": "机械臂复位",
}
COLORS = {
    "blue": ("蓝", "#579aff"),
    "orange": ("橙", "#ff8a41"),
    "yellow": ("黄", "#fadc45"),
}


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


def clock(records):
    """The next received observation is the earliest admissible time for a frame."""
    h = records["history"]
    first, second = records["user"]
    start = first["when"]
    times = [t["started"] - start for t in h]
    times[0] = 0
    times[second["tick"]] = second["when"] - start
    assert times == sorted(times) and second["tick"] == 6
    # The final camera read is made by the simulator, without a subsequent
    # policy request. Its acquisition time is unknown. Show it on the end card.
    finish = h[-1]["done"] - start
    assert finish > times[-1]
    i = -1
    for j in range(ceil(finish * FPS / 1e9)):
        stamp = j * 1_000_000_000 // FPS
        i = bisect_right(times, stamp) - 1
        yield i, stamp, stamp + start < h[i]["decided"]
    # The last policy call can be shorter than one displayed frame.
    # Keep its camera observation as the final time sample, then the end card.
    if i < len(h) - 1:
        yield len(h) - 1, finish, False
    for _ in range(FPS * 2):
        yield len(h), finish, False


def decode(video, row, index, root):
    import cv2
    import numpy as np

    name = video.name.split("0000000_")[-1].removesuffix("_success.mp4")
    cap = cv2.VideoCapture(str(video), cv2.CAP_FFMPEG)
    try:
        assert cap.isOpened() and int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == len(row) + 1
        for i in range(len(row) + 1):
            valid, bgr = cap.read()
            assert valid and bgr.shape == (480, 640, 3)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            if i < len(row) and row[i]["event"] == "policy":
                r = row[i]
                path = root / ("part-%d" % r["part"]) / ("rgb-%04d.npz" % r["offset"])
                if path.is_file():
                    with np.load(path, allow_pickle=False) as f:
                        raw = f[name]
                        assert sha256(raw.tobytes()).hexdigest() == r["images"][name]
                        error = float(cv2.absdiff(raw, rgb).mean())
                        assert error < 8
                        index.setdefault(name, {})[str(i)] = round(error, 4)
            yield rgb
        assert not cap.read()[0]
    finally:
        cap.release()


@lru_cache(maxsize=None)
def font(size, heavy=False):
    from PIL import ImageFont

    file = "NotoSansCJK-" + ("Bold" if heavy else "Regular") + ".ttc"
    return ImageFont.truetype("/usr/share/fonts/opentype/noto/" + file, size, index=2)


def put(draw, x, y, text, size, ink=WHITE, bold=False):
    draw.text((x, y), text, font=font(size, bold), fill=ink, anchor="lm")


def backdrop(frames):
    from PIL import Image, ImageDraw

    pic = Image.new("RGB", (W, H), INK)
    g = ImageDraw.Draw(pic)
    for raw, (x, y, w, label) in zip(
        frames,
        [
            (48, 124, 960, "头部相机"),
            (1020, 124, 472, "左腕"),
            (1020, 490, 472, "右腕"),
        ],
        strict=True,
    ):
        pic.paste(
            Image.fromarray(raw).resize((w, 3 * w // 4), Image.Resampling.BILINEAR),
            (x, y),
        )
        g.rounded_rectangle(
            (x + 12, y + 12, x + 41 + len(label) * 21, y + 49), 7, fill=INK
        )
        put(g, x + 26, y + 30, label, 20)
    put(g, 48, 45, "Agent-RUA    /    途中改口", 34, WHITE, True)
    put(
        g,
        48,
        88,
        "RoboDojo     ·     27B     ·     兼容仿真     ·     开发布局 00",
        21,
        MUTED,
    )
    put(g, 630, 88, "从底向上叠放，完成后复位", 21, MUTED)
    put(g, 1274, 88, "按控制端实测时间回放", 21, MUTED)
    return pic


def label(pic, h, stats, i, ns, waiting, finish):
    from PIL import ImageDraw

    g = ImageDraw.Draw(pic)
    finished = i == len(h)
    edited = i >= 6
    order = stats["goal"] if edited else stats["initial"]
    put(
        g,
        630,
        43,
        "新要求" if edited else "原要求",
        24,
        GREEN if edited else WHITE,
        True,
    )
    for n, key in enumerate(order):
        x = 751 + n * 134
        chinese, color = COLORS[key]
        g.ellipse((x, 28, x + 30, 58), fill=color)
        put(g, x + 44, 43, chinese, 25, WHITE, True)
        if n < 2:
            put(g, x + 91, 43, "→", 23, MUTED)
    put(
        g,
        1274,
        42,
        f"{ns / 1e9:05.2f} s" if not finished else "结束定格",
        28,
        WHITE,
        True,
    )
    if finished:
        title = "原生判定成功"
        detail = "蓝在下、黄在中、橙在上。最后一张仿真画面定格 2 秒。"
    elif not edited:
        title = "第一次看图" if waiting and i == 0 else "按原要求靠近"
        detail = "画面与指令送入模型。等待期间不提前展示下一帧。"
    elif h[i]["event"] in ("freeze", "withdraw"):
        title = "收到改口，保持后撤回"
        detail = f"第 6 步后改口。{stats['user_to_guard_ms']:.1f} ms 作出保持决定，旧动作没有再下发。"
    elif waiting and h[i]["offset"] == 0:
        title = "重看现场，等待新计划"
        detail = "已经撤回到可重新规划的位置，使用新画面和新要求重新选择。"
    else:
        title = TERMS[h[i]["stage"]]
        detail = f"改口后 {stats['new_action_ms'] / 1000:.2f} 秒开始新动作。当前按蓝、黄、橙执行。"
    put(g, 48, 892, title, 31, GREEN, True)
    put(g, 48, 944, detail, 23, WHITE)
    put(g, 1274, 892, f"已下发  {i:03} / {len(h)}", 22, WHITE, True)
    put(g, 1274, 944, "离散文字输入，无音频", 21, MUTED)
    g.rectangle((48, 978, 1491, 982), fill=SOFT)
    g.rectangle((48, 978, 48 + int(1443 * ns / finish), 982), fill=GREEN)
    return pic


def render(root, official, out):
    import cv2

    cv2.setNumThreads(1)
    if out.exists() or out.with_suffix(".json").exists():
        raise FileExistsError(out)
    plan = read(root / "protocol.json")["protocol"]
    assert plan["profile"] == "27b" and not plan["seed"]
    assert (plan["dialogue"], plan["reaction"]) == ("correct", "refresh")
    assert official.name == (root / "run_id").read_text().strip()
    episode = root / "000"
    h = load_lines(episode / "supervisor.jsonl")
    data = dict(
        history=h,
        user=load_lines(root / "user.jsonl")[:2],
        parts=[load_lines(p) for p in sorted(episode.glob("part-*/policy.jsonl"))],
    )
    stats = score(plan, data, read(official / "_result.json")["details"]["0"])
    assert (
        stats["recovered"] and stats["stale_actions"] == 0 and stats["steps"] == len(h)
    )
    assert stats["initial"] == ["blue", "orange", "yellow"] and stats["goal"] == stats[
        "final"
    ] == ["blue", "yellow", "orange"]
    videos = [official / f"episode_0000000_{k}_success.mp4" for k in LENSES]
    index = {}
    readers = [decode(v, h, index, episode) for v in videos]
    args = [
        "ffmpeg",
        "-n",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{W}x{H}",
        "-r",
        str(FPS),
        "-i",
        "pipe:0",
        "-an",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-threads",
        "3",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-movflags",
        "+faststart",
        str(out),
    ]
    prev = -1
    stamps = list(clock(data))
    with subprocess.Popen(args, stdin=subprocess.PIPE) as encoder:
        for i, ns, waiting in stamps:
            if i != prev:
                assert i == prev + 1
                base = backdrop([next(r) for r in readers])
                prev = i
            frame = label(base.copy(), h, stats, i, ns, waiting, stamps[-1][1])
            encoder.stdin.write(frame.tobytes())
        encoder.stdin.close()
        assert encoder.wait() == 0
    assert all(next(r, None) is None for r in readers)
    store(
        out.with_suffix(".json"),
        dict(
            fps=FPS,
            source_frames=len(h) + 1,
            frames=len(stamps),
            episode=stats,
            policy_ns=stamps[-1][1],
            end_card_frames=2 * FPS,
            video=checksum(out),
            source={v.name: checksum(v) for v in videos},
            rgb_mean_abs_error=index,
            frame_times=[
                (j, i, ns)
                for j, (i, ns, _) in enumerate(stamps)
                if not j or stamps[j - 1][0] != i
            ],
        ),
    )
    print(out, len(stamps), stats["new_action_ms"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ("root", "official", "out"):
        ap.add_argument("--" + arg, required=True, type=Path)
    args = ap.parse_args()
    if not __debug__:
        raise RuntimeError("Checks must be enabled")
    render(**vars(args))
