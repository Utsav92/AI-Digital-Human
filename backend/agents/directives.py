"""Inline animation directives and streaming sentence segmentation.

The LLM may prefix a reply with ``[[expression=curious]] [[gesture=nod]]``. Directives are
parsed out of the token stream, validated against allowlists and never spoken. Anything not
on the allowlist is dropped, so the model cannot trigger arbitrary engine actions.
"""
from __future__ import annotations

import re

EXPRESSIONS = {"neutral", "friendly", "curious", "excited", "thoughtful", "concerned", "confused", "surprised",
               "empathetic"}
GESTURES = {"wave", "nod", "shake_head", "point", "explain", "shrug", "think", "present", "greet"}

_DIRECTIVE = re.compile(r"\[\[\s*(expression|gesture)\s*=\s*([a-zA-Z_]+)\s*\]\]")
_SENT_END = re.compile(r"([.!?;:…])(\s+|$)")
_SOFT_END = re.compile(r"([,])\s+")


def validate_directive(kind: str, value: str) -> str | None:
    value = value.lower()
    allowed = EXPRESSIONS if kind == "expression" else GESTURES
    return value if value in allowed else None


class StreamSegmenter:
    """Turns an LLM token stream into speakable sentences plus directive events."""

    def __init__(self, first_min_chars: int = 24, min_chars: int = 40, soft_break_chars: int = 90) -> None:
        self.buf = ""
        self.first = True
        self.first_min_chars = first_min_chars
        self.min_chars = min_chars
        self.soft_break_chars = soft_break_chars

    def _extract_directives(self) -> list[tuple[str, str]]:
        out = []
        for m in _DIRECTIVE.finditer(self.buf):
            v = validate_directive(m.group(1), m.group(2))
            if v:
                out.append((m.group(1), v))
        self.buf = _DIRECTIVE.sub("", self.buf)
        return out

    def feed(self, token: str) -> list[tuple[str, str]]:
        """Returns events: ("expression"|"gesture", name) or ("sentence", text)."""
        self.buf += token
        # hold back a possibly incomplete directive
        if "[[" in self.buf and "]]" not in self.buf[self.buf.rfind("[["):]:
            return []
        events = self._extract_directives()
        while True:
            min_c = self.first_min_chars if self.first else self.min_chars
            cut = None
            for m in _SENT_END.finditer(self.buf):
                if m.end() >= min_c:
                    cut = m.end()
                    break
            if cut is None and len(self.buf) >= self.soft_break_chars:
                soft = [m.end() for m in _SOFT_END.finditer(self.buf) if m.end() >= min_c]
                cut = soft[0] if soft else None
            if cut is None:
                break
            sent, self.buf = self.buf[:cut].strip(), self.buf[cut:]
            if clean := clean_for_speech(sent):
                events.append(("sentence", clean))
                self.first = False
        return events

    def flush(self) -> list[tuple[str, str]]:
        events = self._extract_directives()
        self.buf = re.sub(r"\[\[[^\]]*$", "", self.buf)  # drop dangling partial tag
        if clean := clean_for_speech(self.buf.strip()):
            events.append(("sentence", clean))
        self.buf = ""
        return events


def clean_for_speech(text: str) -> str:
    text = re.sub(r"[*_#`>]+", "", text)  # stray markdown
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    return re.sub(r"\s+", " ", text).strip()
