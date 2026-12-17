"""Streaming 16 kHz speech input. No microphone, remote recognizer or command execution."""

from collections import deque
from hashlib import sha256
from pathlib import Path
import re

RATE = 16_000
BLOCK = 320
LEVEL = 0.008
ATTACK = 2
TRAIL = 16
TIMEOUT = 450

ASR = {
    "decoder-epoch-99-avg-1.onnx": "2e3b5ec371f8899ee6acd829fd753ba45772df57a91bdf37cde3136354e7db7d",
    "encoder-epoch-99-avg-1.int8.onnx": "8fa764187a261844f859d7143ebaa563af5d10adfece4c18a8f414c88cba2a9b",
    "joiner-epoch-99-avg-1.onnx": "5f2adc585dd1bec6421c8bb8660d2a73fc8b9ceb24491ef51399ba2a2f0fc31b",
    "tokens.txt": "a8e0e4ec53810e433789b54a5c0134a7eaa2ffca595a6334d54c00da858841d3",
}


def recognizer(folder):
    import sherpa_onnx

    files = {}
    for name, digest in ASR.items():
        p = Path(folder) / "asr" / name
        if sha256(p.read_bytes()).hexdigest() != digest:
            raise ValueError("Changed recognizer file: " + name)
        files[re.split("[-.]", name)[0]] = str(p)
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        **files,
        num_threads=1,
        sample_rate=RATE,
        provider="cpu",
        decoding_method="modified_beam_search",
        max_active_paths=8,
    )


def cancel(text):
    """Only final transcripts may supply an instruction. An empty decode holds."""
    t = re.sub(r"[\s，。！？,.!?]", "", text.lower())
    return not t or any(
        s in t for s in ("停", "取消", "别动", "不要动", "中止", "stop", "cancel")
    )


class Detector:
    """Emit one onset, then either end on silence or fail closed on timeout."""

    def __init__(self):
        self.quiet = self.voiced = self.length = 0
        self.active = False

    def sample(self, level):
        self.voiced = self.voiced + 1 if level >= LEVEL else 0
        self.quiet = 0 if level >= LEVEL else self.quiet + 1
        if self.active:
            self.length += 1
            if self.length >= TIMEOUT or self.quiet >= TRAIL:
                timeout = self.length >= TIMEOUT
                self.__init__()
                return "timeout" if timeout else "end"
        elif self.voiced == ATTACK:
            self.length = ATTACK
            self.active = True
            return "onset"
        return ""


class Listener:
    """Decode each PCM block once. Publish onset before any model call on the block."""

    def __init__(self, model):
        self.model = model
        self.vad = Detector()
        self.start()

    def start(self):
        self.stream = self.model.create_stream()
        self.partial = ""
        self.pre_roll = deque(maxlen=22)

    def decode(self):
        while self.model.is_ready(self.stream):
            self.model.decode_stream(self.stream)
        return self.model.get_result(self.stream).strip()

    def feed(self, samples, publish):
        import numpy as np

        if (
            samples.shape != (BLOCK,)
            or samples.dtype != np.float32
            or not np.isfinite(samples).all()
        ):
            raise ValueError("Expected exactly 20 ms of 16 kHz mono float32 audio")
        rms = float(np.sqrt(np.mean(samples * samples)))
        event = self.vad.sample(rms)
        if event == "onset":
            publish("onset", "")
            # Align decoder context to the detected event. A different
            # number of idle robot ticks must not change word boundaries.
            missing = self.pre_roll.maxlen - len(self.pre_roll)
            if missing:
                self.stream.accept_waveform(
                    RATE, np.zeros(BLOCK * missing, dtype=np.float32)
                )
            for frame in self.pre_roll:
                self.stream.accept_waveform(RATE, frame)
        elif not event and not self.vad.active:
            self.pre_roll.append(samples.copy())
            return rms
        self.stream.accept_waveform(RATE, samples)
        if event in ("timeout", "end"):
            if event == "end":
                # The transducer operates on groups of frames. Flush only
                # after a causal endpoint, never feed future audio as padding.
                self.stream.accept_waveform(RATE, np.zeros(6400, dtype=np.float32))
                self.stream.input_finished()
                text = self.decode()
            else:
                text = ""
            publish("final", text)
            self.start()
        else:
            t = self.decode()
            if self.vad.active and t and t != self.partial:
                self.partial = t
                publish("partial", t)
        return rms
