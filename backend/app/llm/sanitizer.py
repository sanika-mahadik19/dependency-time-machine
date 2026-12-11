from __future__ import annotations

import re

_ANSI_RE = re.compile(r"\x1B\[[0-9;]*[A-Za-z]")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_INJECTION_PATTERNS = [
    re.compile(r"<\|im_start\|>|<\|im_end\|>", re.IGNORECASE),
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"^\s*#{1,4}\s*system\b.*$", re.IGNORECASE | re.MULTILINE),
]


def sanitize_untrusted_text(text: str, *, max_chars: int = 2500) -> str:
    """Strip ANSI, control chars, and common prompt-injection markers; enforce length cap."""
    cleaned = _ANSI_RE.sub("", text or "")
    cleaned = _CONTROL_RE.sub("", cleaned)
    for pat in _INJECTION_PATTERNS:
        cleaned = pat.sub("[REDACTED_UNTRUSTED_DIRECTIVE]", cleaned)
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "\n...[truncated]"
    return cleaned
