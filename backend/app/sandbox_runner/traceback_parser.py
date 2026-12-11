from __future__ import annotations

import re
from dataclasses import dataclass

_FRAME_RE = re.compile(r'File "([^"]+)", line (\d+), in ([^\n]+)')
_EXC_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Warning)):\s*(.+)$", re.MULTILINE)


@dataclass(frozen=True)
class ParsedTraceback:
    exception_type: str
    message: str
    innermost_file: str | None
    innermost_line: int | None
    innermost_func: str | None


def parse_pytest_traceback(traceback_text: str, *, workspace_prefix: str = "/workspace/") -> ParsedTraceback:
    """Deterministically extract exception type, message, and innermost target-repo frame."""
    frames = _FRAME_RE.findall(traceback_text or "")
    target_frames = [
        f for f in frames if "site-packages" not in f[0] and "_pytest" not in f[0]
    ]
    chosen = target_frames[-1] if target_frames else (frames[-1] if frames else None)

    innermost_file: str | None = None
    innermost_line: int | None = None
    innermost_func: str | None = None
    if chosen:
        raw_path, line_str, func = chosen
        innermost_file = raw_path.replace(workspace_prefix, "").lstrip("/")
        innermost_line = int(line_str)
        innermost_func = func.strip()

    exc_matches = _EXC_RE.findall(traceback_text or "")
    exc_type = exc_matches[-1][0] if exc_matches else "UnknownError"
    exc_msg = exc_matches[-1][1].strip()[:400] if exc_matches else ""

    return ParsedTraceback(
        exception_type=exc_type,
        message=exc_msg,
        innermost_file=innermost_file,
        innermost_line=innermost_line,
        innermost_func=innermost_func,
    )
