"""Helpers for putting untrusted text (mail, files, web, repos, model output) into prompts.

Such text always goes inside <data> blocks; these keep it from closing the block early and
posing as instructions.
"""

from __future__ import annotations

import re


def esc(s: str) -> str:
    """Stop data from closing its <data> block and posing as instructions."""
    return re.sub(r"</?\s*data", lambda m: m.group(0).replace("<", "‹"), s, flags=re.I)


def attr(s: str) -> str:
    return esc(s).replace('"', "'").replace(">", "›").replace("<", "‹")
