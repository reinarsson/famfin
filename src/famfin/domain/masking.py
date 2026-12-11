from __future__ import annotations

import re

_DIGITS = re.compile(r"\d{5,}")


# File names can carry account numbers, so they are masked; see docs/SPEC.md "Import flow".
def mask_file_name(name: str) -> str:
    return _DIGITS.sub(lambda m: "****" + m.group()[-3:], name)
