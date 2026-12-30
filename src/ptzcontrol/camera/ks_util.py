"""Platform-neutral helpers for Windows Kernel Streaming (KS) property data."""
from __future__ import annotations

import struct
from typing import Optional


def parse_basic_support(data: bytes) -> Optional[tuple[int, int, int]]:
    """KSPROPERTY_DESCRIPTION -> (min, max, step) from the first range member list."""
    if len(data) < 40 + 16 + 8:
        return None
    members_count = struct.unpack_from("<I", data, 32)[0]
    if members_count < 1:
        return None
    members_flags, members_size = struct.unpack_from("<II", data, 40)
    if members_flags not in (1, 2):     # KSPROPERTY_MEMBER_RANGES / STEPPEDRANGES
        return None
    # Drivers (e.g. usbvideo.sys) often flag RANGES but send a 16-byte KSPROPERTY_STEPPING_LONG;
    # trust MembersSize: 16 = (step, reserved, min, max), 8 = (min, max).
    if members_size >= 16 and len(data) >= 72:
        step, _res, lo, hi = struct.unpack_from("<IIii", data, 56)
        return int(lo), int(hi), max(1, int(step))
    lo, hi = struct.unpack_from("<ii", data, 56)
    return int(lo), int(hi), 1
