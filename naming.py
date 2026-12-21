"""File name templates for saved and edited clips

Tokens: {YYYY} {YY} {MM} {DD} {hh} {mm} {ss}. {len} and {source} were removed (user asked 2026-12-15):
in old templates they render as nothing
"""
from __future__ import annotations

import re
from datetime import datetime

DEFAULT_CLIP = "{YYYY}.{MM}.{DD}_{hh}-{mm}_clip"
DEFAULT_EDIT = "{YYYY}.{MM}.{DD}_{hh}-{mm}_edited"
TOKENS_HELP = "{YYYY} {MM} {DD} {hh} {mm} {ss}"
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _len(seconds: float | None) -> str:
    if not seconds:
        return ""
    m = seconds / 60
    if m >= 1:
        r = round(m)
        return f"{r}min" if abs(m - r) < 0.05 else f"{m:.1f}min"
    return f"{int(round(seconds))}s"


def render(template: str, when: datetime | None = None, seconds: float | None = None,
           source: str = "", fallback: str = DEFAULT_CLIP) -> str:
    when = when or datetime.now()
    values = {
        "YYYY": f"{when:%Y}", "YY": f"{when:%y}", "MM": f"{when:%m}", "DD": f"{when:%d}",
        "hh": f"{when:%H}", "mm": f"{when:%M}", "ss": f"{when:%S}", "len": "", "source": "",
    }
    out = re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), template or fallback)
    out = _BAD.sub("-", out).strip(" .")
    out = re.sub(r"[_\-. ]{2,}", lambda m: m.group(0)[0], out)  # collapse separators left by empty tokens
    return out or render(fallback, when, seconds, source, DEFAULT_CLIP)
