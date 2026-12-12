"""Turn the engine's formatted strings into values that can be compared.

MakeMKV reports several title facts as display strings rather than numbers: duration arrives as "0:50:25" and
size as "11.9 GB". Matching a disc against a catalogue needs exact numbers, so this module parses them.

Nothing here knows about the engine or Qt; these are plain functions over strings, which keeps them testable
without a disc or a session.
"""

import re
from typing import Optional

# MakeMKV reports durations as H:MM:SS. Longer playlists can exceed a day, and other tools write that as D.H:MM:SS
# (the dot separates the day count from the hours) or D:H:MM:SS, so accept those shapes too rather than assuming one.
_DAYS_DOT_RE = re.compile(r"^(\d+)[.,](\d+):(\d+):(\d+)$")
_DAYS_COLON_RE = re.compile(r"^(\d+):(\d+):(\d+):(\d+)$")
_CLOCK_RE = re.compile(r"^(\d+):(\d+):(\d+)$")
_MINUTES_RE = re.compile(r"^(\d+):(\d+)$")

# "11.9 GB", "500 MB", "12345". The IEC spellings (KiB, MiB, ...) are binary; the short ones are decimal, which is
# how MakeMKV reports disc sizes.
_SIZE_RE = re.compile(r"^\s*([\d.,]+)\s*([KMGT]?I?B?)\s*$", re.IGNORECASE)
_SIZE_UNITS = {
    "": 1,
    "B": 1,
    "KB": 1000,
    "MB": 1000 ** 2,
    "GB": 1000 ** 3,
    "TB": 1000 ** 4,
    "KIB": 1024,
    "MIB": 1024 ** 2,
    "GIB": 1024 ** 3,
    "TIB": 1024 ** 4,
}

# Disc volume labels use these as separators between words and a disc number.
_LABEL_SEPARATORS = re.compile(r"[_\-.]+")
# A word that introduces a disc/volume number, e.g. "DISC 2", "VOL 3", "DVD 1". Season markers are deliberately
# absent: they identify *which* season a disc belongs to, so stripping them would merge discs from different seasons.
_DISC_WORD_RE = re.compile(r"\b(?:D|DISC|DISKS?|DVD|V|VOL|VOLUMES?|CD)\s?\d{1,2}\b", re.IGNORECASE)
_TRAILING_NUMBER_RE = re.compile(r"\s\d{1,2}$")


def parse_duration_seconds(text: Optional[str]) -> Optional[int]:
    """Seconds from a MakeMKV duration string, or None if it is not one.

    Accepts M:SS, H:MM:SS, D.H:MM:SS and D:H:MM:SS. Returns None for blank or unparseable input rather than
    raising, because a title with an unreadable duration is a real case; the caller should treat it as unknown
    instead of guessing zero.
    """
    if not text:
        return None
    raw = text.strip()
    match = (
        _DAYS_DOT_RE.match(raw)
        or _DAYS_COLON_RE.match(raw)
        or _CLOCK_RE.match(raw)
        or _MINUTES_RE.match(raw)
    )
    if match is None:
        return None
    groups = [int(part) for part in match.groups()]
    if len(groups) == 4:
        days, hours, minutes, seconds = groups
    elif len(groups) == 3:
        days, hours, minutes, seconds = 0, *groups
    else:
        days, hours, minutes, seconds = 0, 0, *groups
    if minutes > 59 or seconds > 59:
        return None
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def parse_size_bytes(text: Optional[str]) -> Optional[int]:
    """Bytes from a MakeMKV size string, or None if it is not one.

    Only a fallback: the engine reports exact bytes through a separate attribute, and that is the value matching
    should use. This handles the human-readable form for display and for engines that omit the numeric one.
    """
    if not text:
        return None
    match = _SIZE_RE.match(text.strip())
    if not match:
        return None
    number, unit = match.group(1), match.group(2).upper()
    if unit not in _SIZE_UNITS:
        return None
    # "11.9" and "1,234" both mean a decimal point/space-separated magnitude.
    cleaned = number.replace(" ", "")
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(",", "")
    else:
        cleaned = cleaned.replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return int(value * _SIZE_UNITS[unit])


def label_key(label: Optional[str], keep_number: bool = False) -> str:
    """Normalize a disc volume label so discs of one set group together.

    "TRANSFORMERS_G1_S2_D7" becomes "TRANSFORMERS G1 S2": separators collapse to spaces, and any disc/volume/season
    marker drops out so disc 2 and disc 3 of a set compare equal.

    A *trailing bare* number is also dropped unless keep_number is set, because on a film it is usually part of the
    title rather than a disc number. "THE_SANTA_CLAUSE_2" must not be treated as disc 2 of "THE_SANTA_CLAUSE", so
    callers matching a film pass keep_number.
    """
    if not label:
        return ""
    upper = _LABEL_SEPARATORS.sub(" ", label.upper()).strip()
    upper = _DISC_WORD_RE.sub(" ", upper)
    if not keep_number:
        upper = _TRAILING_NUMBER_RE.sub("", upper)
    return re.sub(r"\s+", " ", upper).strip()