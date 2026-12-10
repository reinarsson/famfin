"""Masking of identifiers that may hide in file names."""

from __future__ import annotations

import re

_DIGITS = re.compile(r"\d{5,}")


def mask_file_name(name: str) -> str:
    """Mask every run of 5 or more digits in *name*, keeping the last 3.

    Export file names can carry account numbers, so the stored and printed name is masked:
    ``statement_12345678.xml`` becomes ``statement_****678.xml``.

    Args:
        name: A file name (no directory).
    """
    return _DIGITS.sub(lambda m: "****" + m.group()[-3:], name)
