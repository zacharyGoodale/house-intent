"""Make assistant text safe to speak: no markdown, links, citations or bare URLs.

Hermes can answer with web-search citations such as ``([example.com](https://example.com/?utm_source=openai))``;
read aloud, those become a string of punctuation and URL parts. ``SpeechTextCleaner`` works on a stream
of deltas: it holds back a word that could still become a URL and any link that has not finished, so each piece it
releases can be cleaned on its own. Plain text passes through unchanged and undelayed. ``clean_for_speech`` cleans a complete reply.
"""
from __future__ import annotations

import re

MAX_HOLD = 3000  # a link that never closes is released rather than held forever

_PAREN_CITATION = re.compile(r"\s*\(\s*(?:\[[^\]\n]*\]\([^)\s]*\)[\s,;]*)+\)")
_PAREN_URL = re.compile(r"\s*\(\s*(?:https?://|www\.)[^\s)]*\s*\)")
_MD_LINK = re.compile(r"\[([^\]\n]*)\]\([^)\s]*\)")
_BARE_URL = re.compile(r"\s*(?:https?://|www\.)\S+")
_LINE_MARK = r"[ \t]*(?:#{1,6}|[-*+]|\d+\.)[ \t]+"  # heading, bullet or numbered item
_MARK_AFTER_NEWLINE = re.compile(r"(?<=\n)" + _LINE_MARK)
_MARK_AT_START = re.compile(r"\A" + _LINE_MARK)
_EMPHASIS = re.compile(r"\*\*|__|[*`]")
_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([.,;:!?])")
_SPACES = re.compile(r"[ \t]{2,}")

_URL_STARTS = ("http://", "https://", "www.")
# A link that can still complete: "[label" or "[label](url" with no closing yet.
_OPEN_LINK = re.compile(r"\[[^\]\n]*(?:\]\([^)\s]*)?$|\[[^\]\n]*\]$")


def clean_for_speech(text: str, line_start: bool = True) -> str:
    """`line_start` says whether `text` begins a line (False for a streamed piece mid-line)."""
    text = _PAREN_CITATION.sub("", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _PAREN_URL.sub("", text)
    text = _BARE_URL.sub("", text)
    if line_start:
        text = _MARK_AT_START.sub("", text)
    text = _MARK_AFTER_NEWLINE.sub("", text)
    text = _EMPHASIS.sub("", text)
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", text)
    text = re.sub(r"\(\s*\)", "", text)
    return _SPACES.sub(" ", text)


class SpeechTextCleaner:
    """Streaming form of ``clean_for_speech``; ``feed(..., final=True)`` releases everything held."""

    def __init__(self) -> None:
        self.pending = ""
        self.line_start = True
        self.mid_word = False  # the last released character was part of a word

    def _cut(self) -> int:
        # Release plain text at once (delivery order matters to the streaming contract); hold only a
        # trailing word that could still become a URL, and any link that has not closed yet.
        cut = len(self.pending)
        tail = re.search(r"\s*(\S*)$", self.pending)
        raw = tail.group(1)
        word = raw.lstrip("(").lower()
        continues = tail.start() == 0 and not tail.group().startswith(tuple(" \t\n")) and self.mid_word
        url_like = not continues and (not word or any(p.startswith(word) or word.startswith(p) for p in _URL_STARTS))
        if raw and (url_like or "[" in word):
            cut = tail.start()  # with the space before it, so a removed URL leaves no stray gap
        head = self.pending[:cut]
        start = head.find("[")
        while start >= 0:
            if _OPEN_LINK.match(head, start):
                # Keep "(" and the space before it with the link so a citation is removed whole.
                back = start
                while back and head[back - 1] in " \t(":
                    back -= 1
                return back
            start = head.find("[", start + 1)
        return cut

    def feed(self, text: str, final: bool = False) -> str:
        self.pending += text
        if final or len(self.pending) > MAX_HOLD:
            cut = len(self.pending)
        else:
            cut = self._cut()
        if not cut:
            return ""
        piece = self.pending[:cut]
        out = clean_for_speech(piece, self.line_start)
        self.line_start = piece.endswith("\n")
        self.mid_word = not piece[-1].isspace()
        self.pending = self.pending[cut:]
        return out
