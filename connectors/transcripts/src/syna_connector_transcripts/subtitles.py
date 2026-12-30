"""Reading subtitle files (WebVTT and SRT) into speaker-labelled segments."""

import html
import re

from .meeting import Segment

# Transcripts come from outside: every pattern reads its text once, however it is written.
_TIMING = re.compile(
    r"(?:(?P<h>\d{1,4}):)?(?P<m>\d{1,2}):(?P<s>\d{2})(?:[.,](?P<f>\d{1,3}))?\s*-->"
)
_VOICE = re.compile(r"(<v(?=[.\s>])[^<>]*>)")
#: The styles between the tag and the name: "<v.loud.slow Alice>".
_VOICE_CLASSES = re.compile(r"\A(?:\.\S*)?")
_TAG = re.compile(r"<[^<>]*>|\{\\[^{}]*\}")
_SRT = re.compile(r"\A\s*(?:\d+[ \t]*\n)?[ \t]*(?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3}\s*-->")
#: "Alice Johnson: ..." as exported by tools that do not use voice tags.
_LABEL = re.compile(r"^([^\W\d_][\w .'\-]{0,39}?):\s+(\S.*)$", re.DOTALL)


def parse_subtitles(text: str) -> list[Segment] | None:
    """Segments of a WebVTT or SRT document, or ``None`` when the text is neither."""
    text = text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").strip()
    if text.startswith("WEBVTT"):
        text = text.partition("\n")[2]
    elif not _SRT.match(text):
        return None
    segments: list[Segment] = []
    for block in re.split(r"\n[ \t]*\n", text):
        lines = block.split("\n")
        # A block without timing is a header, a note, a style or a region definition.
        timing = next((i for i, line in enumerate(lines) if "-->" in line), None)
        match = _TIMING.search(lines[timing]) if timing is not None else None
        if match is None:
            continue
        seconds = int(match["h"] or 0) * 3600 + int(match["m"]) * 60 + int(match["s"])
        start = seconds + int((match["f"] or "0").ljust(3, "0")) / 1000
        segments.extend(_cue("\n".join(lines[timing + 1 :]), start))
    return _label_speakers(segments)


def _cue(payload: str, start: float) -> list[Segment]:
    """The speech of one cue: a voice tag starts a turn of the person it names."""
    found: list[Segment] = []
    speaker: str | None = None
    for part in _VOICE.split(payload):
        if _VOICE.fullmatch(part):
            speaker = html.unescape(_VOICE_CLASSES.sub("", part[2:-1])).strip() or None
            continue
        line = " ".join(html.unescape(_TAG.sub("", part)).split())
        if line:
            found.append(Segment(speaker, start, line))
    return found


def _label_speakers(segments: list[Segment]) -> list[Segment]:
    """Read "Name: text" prefixes as speakers when most of the unlabelled lines have one."""
    unlabelled = [s for s in segments if s.speaker is None]
    labelled = [s for s in unlabelled if _LABEL.match(s.text)]
    if not labelled or len(labelled) * 2 < len(unlabelled):
        return segments
    result = []
    for segment in segments:
        match = _LABEL.match(segment.text) if segment.speaker is None else None
        result.append(Segment(match[1].strip(), segment.start, match[2]) if match else segment)
    return result
