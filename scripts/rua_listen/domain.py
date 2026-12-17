"""Optional streaming domain vocabulary and a measured colour palette.

No command transcription, task schedule, asset colour or object identity is
provided to either component. Both can run independently of the other.
"""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory

COLOURS = "红色 蓝色 黄色 绿色 紫色 黑色 白色 粉色 橙色 透明 灰色 棕色 银色 金色"
WORDS = (
    "方块 托盘 盒子 积木 夹爪 机械臂 按钮 杯子 圆盘 饮料 瓶子 盘子 开关 书本 抽屉 容器 木块 "
    "移动 放下 拿起 放到 改用 改成 换成 保持 不变 停止 取消 暂停 别动 右边 左边 前面 后面 上面 下面"
)
VOCABULARY = tuple((COLOURS + " " + WORDS).split())
BIAS = 2.5
MODES = ("plain", "lexicon", "buttons", "both")


def recognizer(root, mode):
    """Bias individual words equally. Never bias a particular command or colour pair."""
    import sherpa_onnx
    import listener

    if mode not in MODES:
        raise ValueError(mode)
    if mode in ("plain", "buttons"):
        return listener.recognizer(root)
    files = {}
    for name, digest in listener.ASR.items():
        p = Path(root) / "asr" / name
        if sha256(p.read_bytes()).hexdigest() != digest:
            raise ValueError("Changed recognizer file")
        files[re.split("[-.]", name)[0]] = str(p)
    with TemporaryDirectory() as d:
        vocabulary = Path(d) / "terms.txt"
        vocabulary.write_text("\n".join(VOCABULARY) + "\n", encoding="utf8")
        return sherpa_onnx.OnlineRecognizer.from_transducer(
            **files,
            num_threads=1,
            sample_rate=listener.RATE,
            provider="cpu",
            decoding_method="modified_beam_search",
            max_active_paths=8,
            hotwords_file=str(vocabulary),
            hotwords_score=BIAS,
        )


def colour(hue):
    """OpenCV H bins of the measured saturated foreground, in half-degrees."""
    if not 0 <= hue < 180:
        raise ValueError("Out-of-range hue")
    for upper, name in (
        (9, "red 红色"),
        (21, "orange 橙色"),
        (36, "yellow 黄色"),
        (81, "green 绿色"),
        (99, "cyan 青色"),
        (131, "blue 蓝色"),
        (157, "purple 紫色"),
        (171, "pink 粉色"),
        (180, "red 红色"),
    ):
        if hue < upper:
            return name
    raise ValueError("Non-finite hue")


def panel(query):
    items = {"piece": [], "tray": []}
    for key, patch in query.current.regions.items():
        items[patch.kind].append(f"{key} = {colour(patch.hue)}")
    lines = [
        "Measured buttons in the CURRENT image:",
        "Pieces 方块: " + (", ".join(items["piece"]) or "none"),
        "Trays 托盘: " + (", ".join(items["tray"]) or "none"),
        "Speech may contain recognition errors. Use the latest request and retain all "
        "unchanged fields. A change of piece alone keeps the earlier tray. "
        "A change of tray alone keeps the earlier piece. Abstain on uncertainty.",
    ]
    return replace(query, feedback="\n".join(x for x in (query.feedback, *lines) if x))


def with_buttons(query, profile, memory, syntax):
    from decide import decide

    return decide(panel(query), profile, memory, syntax)
