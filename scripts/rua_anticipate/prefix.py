"""Causal read-only view of a recognizer. No knowledge of audio injection times."""

from dataclasses import dataclass

# One 20 ms packet per step. Never route a draft into the servo inbox.
AFTER_UPDATE = 7
WITHOUT_UPDATE = 11
LEVEL = 0.008


@dataclass(frozen=True)
class Prefix:
    onset: int
    observed: int
    last_voice: int
    partial: int
    words: str


class Reader:
    """Look at completed packets only. The servo continues to receive onsets and finals."""

    def __init__(self):
        self.index = -1
        self.onset = self.last_voice = self.partial = -1
        self.words = ""
        self.active = False
        self.final = None

    def update(self, index, level, events):
        if index != self.index + 1:
            raise ValueError("Audio packets out of order")
        self.index = index
        for kind, text in events:
            if kind == "onset" and not self.active:
                self.active = True
                self.onset = self.last_voice = index
                self.partial = -1
                self.words = ""
                self.final = None
            elif kind == "partial" and self.active:
                self.partial = index
                self.words = text
            elif kind == "final" and self.active:
                self.active = False
                self.final = (index, text)
            else:
                raise ValueError("Unexpected recognition event")
        if self.active and level >= LEVEL:
            self.last_voice = index

    def candidate(self):
        if not self.active or not self.words:
            return None
        quiet = self.index - self.last_voice
        early = self.partial >= self.last_voice and quiet >= AFTER_UPDATE
        if early or quiet >= WITHOUT_UPDATE:
            return Prefix(
                self.onset, self.index, self.last_voice, self.partial, self.words
            )
        return None

    def confirms(self, prefix, words):
        # Even an identical final string cannot rescue an interrupted hypothesis.
        return (
            not self.active
            and self.final is not None
            and self.final[0] > prefix.observed
            and prefix.onset == self.onset
            and prefix.words == self.words == words == self.final[1]
            and self.partial == prefix.partial
            and self.last_voice == prefix.last_voice
        )
