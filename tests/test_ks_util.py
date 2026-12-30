import struct

from ptzcontrol.camera.ks_util import parse_basic_support


def _desc(members_flags, payload):
    # KSPROPERTY_DESCRIPTION (40 bytes, MembersListCount at offset 32) + MEMBERSHEADER (16) + payload
    desc = struct.pack("<II16sIIII", 1, 0, b"\0" * 16, 0, 0, 1, 0)
    header = struct.pack("<IIII", members_flags, len(payload), 1, 0)
    return desc + header + payload


def test_stepped_range():
    data = _desc(2, struct.pack("<IIii", 1, 0, -10, 10))
    assert parse_basic_support(data) == (-10, 10, 1)


def test_plain_range():
    data = _desc(1, struct.pack("<ii", 100, 1000))
    assert parse_basic_support(data) == (100, 1000, 1)


def test_real_ptz_pro2_zoom_answer():
    # captured from the PTZ Pro 2 via IOCTL_KS_PROPERTY on 2026-11-28 (RANGES flag + stepping layout)
    raw = bytes.fromhex("0300000048000000a09be997eabdcf11a5d628db04c1000003000000000000000100000000000000"
                        "01000000100000000100000000000000010000000000000064000000e8030000")
    assert parse_basic_support(raw) == (100, 1000, 1)


def test_values_or_short_buffers_are_ignored():
    assert parse_basic_support(_desc(3, struct.pack("<i", 5))) is None
    assert parse_basic_support(b"\0" * 20) is None
