"""Prepare deterministic Mandarin fixtures locally. Inference sees only the PCM."""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path

import numpy as np

from listener import BLOCK, RATE

MODEL = "csukuangfj/sherpa-onnx-vits-zh-ll"
REV = "7ddf37bcacf05ed56afee360d96835be633a5265"
FILES = {
    "model.onnx": "6c349bdd73dc928234dd7bc86929748bba32cd5264d32d915bf7b7aa0595965b",
    "tokens.txt": "34b035b9aeb070df6188b022f29c00e0e142c7ade9f25611ced65db5e9cc8402",
    "lexicon.txt": "b3a82f16b286c424953dea3686039e7ab465fa8e15d87ef8abd0ec69175beb21",
}
ACK = "收到，我正在根据画面移动机械臂。"


def renderer(root):
    import sherpa_onnx

    folder = Path(root) / "tts16"
    for fn, check in FILES.items():
        if sha256((folder / fn).read_bytes()).hexdigest() != check:
            raise ValueError("Speech synthesis weights changed")
    cfg = sherpa_onnx.OfflineTtsVitsModelConfig(
        model=str(folder / "model.onnx"),
        tokens=str(folder / "tokens.txt"),
        lexicon=str(folder / "lexicon.txt"),
        noise_scale=0.0,
        noise_scale_w=0.0,
    )
    tts = sherpa_onnx.OfflineTts(
        sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                vits=cfg, num_threads=1, provider="cpu"
            )
        )
    )

    @lru_cache(maxsize=64)
    def render(sentence, voice=4, speed=1.0):
        audio = tts.generate(sentence, sid=voice, speed=speed)
        x = np.asarray(audio.samples)
        if audio.sample_rate != RATE or not len(x) or not np.isfinite(x).all():
            raise ValueError("Invalid voice generation")
        signal = np.flatnonzero(np.abs(x) > 0.02)
        if not len(signal):
            raise ValueError("No audible signal")
        # Only the fixture builder sees both ends. The simulated source
        # plays the resulting signal causally with 20 ms codec packets.
        a, b = max(0, signal[0] - BLOCK), min(len(x), signal[-1] + 1 + BLOCK)
        sampled = np.rint(np.clip(x[a:b], -1, 1) * 30000).astype("<i2")
        result = np.pad(sampled, (0, -len(sampled) % BLOCK))
        result.setflags(write=False)
        return result

    return render
