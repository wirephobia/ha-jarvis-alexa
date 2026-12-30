"""Waiting phrases, recorded once in Jarvis's own voice and played by Alexa.

Alexa only plays clips from a public web address with a certificate it trusts (it
doesn't trust Home Assistant Cloud's), as 48 kbps MPEG-2 MP3. They live in this
repository's audio folder and are served by jsDelivr from a fixed release tag, so a
new or changed clip needs a new release and CLIP_RELEASE set to it.
"""

from __future__ import annotations

from typing import NamedTuple

CLIP_RELEASE = "v0.1.20"
CLIP_BASE = f"https://cdn.jsdelivr.net/gh/wirephobia/ha-jarvis-alexa@{CLIP_RELEASE}/audio/"


class Clip(NamedTuple):
    """One recording: file name, length in seconds and the words in it."""

    file: str
    seconds: float
    words: str

    @property
    def ssml(self) -> str:
        return f'<speak><audio src="{CLIP_BASE}{self.file}"/></speak>'


HOLDING_CLIPS = (
    Clip("brilliant.mp3", 3.4, "One moment. I'm brilliant, not instant."),
    Clip("hamster.mp3", 3.0, "Bear with me. The hamster's getting back on its wheel."),
    Clip("amongst.mp3", 2.5, "Just checking. Talk amongst yourselves."),
    Clip("butlers.mp3", 3.1, "One second. Good butlers are never rushed."),
    Clip("nap.mp3", 2.4, "Just a tick. I was having a nap."),
    Clip("wrong.mp3", 3.0, "Leave it with me. What could possibly go wrong?"),
    Clip("getup.mp3", 2.7, "I'm on it. No, no, don't get up."),
    Clip("brain.mp3", 2.8, "Hold on. I only have the one brain."),
    Clip("everything.mp3", 3.2, "Give me a moment. I do everything round here."),
    Clip("contain.mp3", 3.3, "Looking now. Do try to contain yourself."),
    Clip("pretend.mp3", 3.8, "Ooh, good one. Let me pretend to think."),
    Clip("glasses.mp3", 2.6, "One moment. I'll just find my glasses."),
)
STILL_WORKING_CLIP = Clip("longer.mp3", 3.6, "This one needs a proper think. I'll shout when I've got it.")
